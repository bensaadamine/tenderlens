"""
THE RUN - each new tender of a family, once, in publication order, against
its knowledge base.

    python tenderlens.py run --group 2510                 # new tenders
    python tenderlens.py run --group 2510 --agent --m3-agent --m4-checks
    python tenderlens.py run --group 2510 --status
    python tenderlens.py run --group 2510 --feedback      # the auditor's verdicts
    python tenderlens.py run --group 2510 --reprocess REF # one tender again

A RUN checks the family's notices not yet in the register, and those still
open, without an award or without documents. Each is first gated, cheaply
(one_tender.gate): only an awarded tender with documents is read; the others
are only recorded (award not found: a list for the auditor). Each tender read
gets its case (one_tender.run_one): alert or watch -> QUARANTINE until the
auditor judges it, close -> BASE. A family's first run reads its past
tenders without the agents; later runs read new tenders with them.

STORAGE, knowledge/kb/<group>/, append-only (a crash loses at most one
tender): register.csv (one event per line; a tender's state is its last
event), cases.jsonl (each case, written before its event), feedback.csv
(the auditor's verdicts: clean -> base, confirmed -> stays out),
award_not_found.jsonl, batches/ (what each run was asked). A verdict or the
trash is one more line; restore appends the line the tender had before;
delete forever is the one rewrite, leaving a "deleted" line.
"""


import argparse
import collections
import csv
import io
import json
import os
import sys
import time

from agents import m1_screener
from agents import m2_spec_auditor
from tools import documents
from pipeline import one_tender
from pipeline import settings
from pipeline.settings import Settings
from tools import paths


# The register's columns ("score" and "observations" are always 0 now; old
# registers keep the columns).
REG_COLS = ["at", "reference", "run_id", "pub_date", "event", "status",
            "pile", "score", "observations", "note"]

# The auditor's verdict file's columns.
FB_COLS = ["reference", "verdict", "note", "reviewer", "date"]

# Routes that wait for the auditor.
QUARANTINE_ROUTES = {"alert", "watch"}

# Statuses gated again on every run.
RECHECK = {"still_open", "award_not_found"}

# A tender the auditor took out (trash, or deleted for good): runs, queues
# and verdicts leave it alone.
GONE = {"trashed", "deleted"}

# Set by the update: print one line per tender read ("reading 3 of 9").
PROGRESS = "TENDERLENS_PROGRESS"


class KB:
    """One family's knowledge base: its register, cases, verdicts, the
    "award not found" list and the runs' settings."""

    def __init__(self, group, root=paths.KB):
        """The family's files, created empty when missing."""
        self.dir = os.path.join(root, group)
        self.reg = os.path.join(self.dir, "register.csv")
        self.fb = os.path.join(self.dir, "feedback.csv")
        self.case_log = os.path.join(self.dir, "cases.jsonl")
        self.unawarded = os.path.join(self.dir, "award_not_found.jsonl")
        self.batches = os.path.join(self.dir, "batches")
        os.makedirs(self.batches, exist_ok=True)
        for path, cols in ((self.reg, REG_COLS), (self.fb, FB_COLS)):
            if not os.path.exists(path):
                with io.open(path, "w", encoding="utf-8", newline="") as f:
                    csv.writer(f).writerow(cols)

    def state(self):
        """reference -> its last register event."""
        st = {}
        with io.open(self.reg, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                st[r["reference"]] = r
        return st

    def append_event(self, **ev):
        """One more register line."""
        ev.setdefault("at", time.strftime("%Y-%m-%d %H:%M:%S"))
        with io.open(self.reg, "a", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=REG_COLS,
                           extrasaction="ignore").writerow(ev)

    def append_case(self, run_id, batch, case):
        """One more case line. After a line cut by a crash (no newline), a
        newline first, so this case is not glued onto it."""
        line = json.dumps({"run_id": run_id, "batch": batch, "case": case},
                          ensure_ascii=False, default=str)
        cut = False
        if os.path.exists(self.case_log) and os.path.getsize(self.case_log):
            with io.open(self.case_log, "rb") as f:
                f.seek(-1, os.SEEK_END)
                cut = f.read(1) != b"\n"
        with io.open(self.case_log, "a", encoding="utf-8") as f:
            f.write(("\n" if cut else "") + line + "\n")

    def append_unawarded(self, entry):
        """One more tender on the "award not found" list."""
        with io.open(self.unawarded, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def cases(self):
        """Every logged case, in order. A line cut by a crash is skipped."""
        out, bad = [], 0
        if not os.path.exists(self.case_log):
            return out, bad
        with io.open(self.case_log, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    bad += 1
        return out, bad

    def events(self, ref):
        """Every register line of one tender, oldest first."""
        with io.open(self.reg, encoding="utf-8", newline="") as f:
            return [r for r in csv.DictReader(f) if r["reference"] == ref]

    def erase(self, ref):
        """Delete forever: every line of `ref` out of the knowledge base's
        files. Each file is written to a copy first and swapped in whole, so
        a crash leaves the old file or the new one."""
        for path, cols in ((self.reg, REG_COLS), (self.fb, FB_COLS)):
            with io.open(path, encoding="utf-8", errors="replace",
                         newline="") as f:
                rows = [r for r in csv.DictReader(f)
                        if (r.get("reference") or "").strip() != ref]
            with io.open(path + ".tmp", "w", encoding="utf-8",
                         newline="") as f:
                w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
            os.replace(path + ".tmp", path)
        for path, where in ((self.case_log, lambda e: e["case"]["reference"]),
                            (self.unawarded, lambda e: e["reference"])):
            if not os.path.exists(path):
                continue
            keep = []
            with io.open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        if where(json.loads(line)) == ref:
                            continue
                    except (ValueError, KeyError, TypeError):
                        pass
                    keep.append(line)
            with io.open(path + ".tmp", "w", encoding="utf-8") as f:
                f.writelines(keep)
            os.replace(path + ".tmp", path)


def known_groups(root=paths.KB):
    """Every category that already has a knowledge base."""
    if not os.path.isdir(root):
        return []
    return sorted(g for g in os.listdir(root)
                  if os.path.exists(os.path.join(root, g, "register.csv")))


def pub_date(row):
    """A notice's publication date (YYYY-MM-DD)."""
    return (row.get(m1_screener.C_PUB) or "").strip()[:10]


def unawarded_entry(ref, row, s):
    """What the "Award not found" list shows for a tender: the notice's
    facts, and the brand names the rules find required (no model), so that
    those can be checked first."""
    m2 = m2_spec_auditor.audit(ref, online=s.online, agent=False,
                               title=row.get(m1_screener.C_TITLE) or "")
    return {"reference": ref, "at": time.strftime("%Y-%m-%d %H:%M"),
            "title": (row.get(m1_screener.C_TITLE) or "").strip(),
            "buyer": (row.get(m1_screener.C_ENTITY) or "").strip(),
            "published": (row.get(m1_screener.C_PUB) or "")[:10],
            "closing": (row.get(m1_screener.C_CLOSE) or "")[:10],
            "brands": [n["name"] for n in m2.get("names") or []
                       if n.get("result") == "finding"]}


def todo_list(notices, group, state):
    """The family's tenders to check, oldest first: new ones, and those to
    gate again (still open, award not found, documents now extracted)."""
    todo = []
    for ref in one_tender.select(notices, group):
        ev = state.get(ref)
        if ev and not ((ev["status"] == "no_documents"
                        and documents.tender_documents(ref))
                       or ev["status"] in RECHECK):
            continue
        todo.append((pub_date(notices[ref]) or "9999", ref))
    return [ref for _, ref in sorted(todo)]


def reprocess_list(kb, notices, group, state, which):
    """Tenders to run again - one processed before its award notice
    existed, under older rules, or without the agents. which: references, or
    "quarantine" / "all". A tender the auditor has judged keeps the
    auditor's verdict and is not re-run."""
    judged = set()
    with io.open(kb.reg, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["event"] == "feedback":
                judged.add(r["reference"])
    if "all" in which:
        refs = [r for r in state if r in notices]
    elif "quarantine" in which:
        refs = [r for r, ev in state.items() if ev["pile"] == "quarantine"]
    else:
        refs = list(which)
    out, skipped, unknown, gone = [], [], [], []
    for ref in refs:
        if (state.get(ref) or {}).get("status") in GONE:
            if not ("all" in which or "quarantine" in which):
                gone.append(ref)
        elif ref not in notices or one_tender.select({ref: notices[ref]},
                                                   group) != [ref]:
            unknown.append(ref)
        elif ref in judged:
            skipped.append(ref)
        else:
            out.append((pub_date(notices[ref]) or "9999", ref))
    if skipped:
        print(f"  not re-run - judged by the auditor: {', '.join(skipped)}")
    if unknown:
        print(f"  not in category {group}: {', '.join(unknown)}")
    if gone:
        print(f"  not re-run - in the trash or deleted: {', '.join(gone)}")
    return [ref for _, ref in sorted(out)]


def run(a):
    """One run: gate each tender, read those to read, write each case then
    its register line. The run's settings are written first, so every case
    can be traced to what produced it. With no model, the run stops before
    the tender and nothing is written for it: the next run starts there."""
    kb = KB(a.group)
    s = Settings.from_args(a)
    notices, wstats, graph = one_tender.load_shared()
    if graph is None:
        sys.exit("the award file selects the tenders to process: run "
                 "python tenderlens.py awards --fetch first")
    state = kb.state()
    if a.reprocess:
        todo = reprocess_list(kb, notices, a.group, state, a.reprocess)
        print(f"  re-run: {len(todo)} tender(s)")
    else:
        todo = todo_list(notices, a.group, state)
    n_base = sum(1 for e in state.values() if e["pile"] == "base")
    print(f"knowledge base: {n_base} tender(s) in base, "
          f"{sum(1 for e in state.values() if e['pile'] == 'quarantine')} "
          f"in quarantine | tenders to check: {len(todo)}")
    if not todo:
        return

    stamp = time.strftime("%Y%m%d-%H%M%S")
    with io.open(os.path.join(kb.batches, f"{stamp}_settings.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"stamp": stamp, "argv": sys.argv[1:],
                   "settings": {k: v for k, v in vars(a).items()
                                if isinstance(v, (str, int, float, bool,
                                                  list, type(None)))},
                   "reprocessed": list(a.reprocess or [])},
                  f, indent=1)
    cases, piles, gated = [], collections.Counter(), collections.Counter()
    progress = os.environ.get(PROGRESS)
    if progress:
        to_read = sum(one_tender.gate(r, notices[r], graph)[0] == "process"
                      for r in todo)
        read = 0
    for i, ref in enumerate(todo, 1):
        run_id = f"{stamp}-{i:04d}"
        row = notices[ref]
        verdict, why = one_tender.gate(ref, row, graph)
        if verdict != "process":
            ev = state.get(ref)
            if ev and ev["status"] == verdict:
                continue
            if verdict == "award_not_found":
                kb.append_unawarded(unawarded_entry(ref, row, s))
            kb.append_event(reference=ref, run_id=run_id,
                            pub_date=pub_date(row), event="gated",
                            status=verdict, pile="none", score=0,
                            observations=0, note=why)
            gated[verdict] += 1
            continue
        if progress:
            read += 1
            print(f"@@ progress {read} {to_read}", flush=True)
        try:
            case = one_tender.run_one(ref, (notices, wstats, graph), s)
        except one_tender.AGENT_DOWN as e:
            print(f"\nstopped at {i}/{len(todo)}: the agents have no model "
                  f"({e}).\n  Run the same command again later (daily quotas "
                  f"reset); it continues from this tender.")
            break
        route = case["route"]
        pile = "quarantine" if route in QUARANTINE_ROUTES else "base"
        case["pile"] = pile
        cases.append(case)
        piles[pile] += 1
        kb.append_case(run_id, stamp, case)
        kb.append_event(reference=ref, run_id=run_id,
                        pub_date=pub_date(row), event="processed",
                        status=route, pile=pile, score=0,
                        observations=0)
        if i % 25 == 0:
            print(f"  {i:4d}/{len(todo)}")

    if gated:
        print("  not processed: " + ", ".join(
            f"{one_tender.GATE[k]} {n}" for k, n in gated.most_common()))
    if not cases:
        if not gated:
            print("  nothing changed: every tender checked is as it was")
        return
    routes = collections.Counter(c["route"] for c in cases)
    print(f"\nbatch {stamp}: {len(cases)} tender(s) - "
          f"{routes['alert']} alert, {routes['watch']} watch, "
          f"{routes['close']} close")
    print(f"  -> base {piles['base']}, quarantine {piles['quarantine']}")


def apply_verdict(kb, state, ref, verdict, note=""):
    """Move one tender by the auditor's verdict (clean -> base, confirmed ->
    stays in quarantine as a real case); says what happened."""
    ev = state.get(ref)
    if verdict not in ("clean", "confirmed"):
        return "skip: verdict must be 'clean' or 'confirmed'"
    if not ev:
        return "skip: not in the register"
    if ev["status"] in GONE:
        return "skip: the tender is in the trash"
    status = "reviewed_clean" if verdict == "clean" else "confirmed"
    if ev["status"] == status:
        return "already applied"
    if ev["pile"] != "quarantine" and verdict == "clean":
        return f"skip: not in quarantine (pile={ev['pile']})"
    had_docs = ev["status"] != "no_documents"
    pile = ("quarantine" if verdict == "confirmed"
            else "base" if had_docs else "none")
    kb.append_event(reference=ref, run_id=ev["run_id"],
                    pub_date=ev["pub_date"], event="feedback",
                    status=status, pile=pile, score=ev["score"],
                    observations=ev["observations"], note=note[:200])
    state[ref] = {**ev, "status": status, "pile": pile}
    return f"{verdict} -> {pile}"


def to_trash(kb, state, ref, note=""):
    """Take a tender out: its requirements leave the base, it leaves the
    queues, runs skip it. One appended line; says what happened."""
    ev = state.get(ref)
    if not ev:
        return "skip: not in the register"
    if ev["status"] in GONE:
        return "skip: already in the trash"
    kb.append_event(reference=ref, run_id=ev["run_id"],
                    pub_date=ev["pub_date"], event="trashed",
                    status="trashed", pile="trash", score=ev["score"],
                    observations=ev["observations"], note=note[:200])
    state[ref] = {**ev, "status": "trashed", "pile": "trash"}
    return "moved to the trash"


def restore(kb, state, ref):
    """Back out of the trash: the line the tender had before, appended
    again, so it returns to the pile it left (its requirements to the base
    if it was there)."""
    ev = state.get(ref)
    if not ev or ev["status"] != "trashed":
        return "skip: not in the trash"
    before = [r for r in kb.events(ref) if r["status"] != "trashed"]
    if not before:
        return "skip: nothing to restore it to"
    back = dict(before[-1], at=time.strftime("%Y-%m-%d %H:%M:%S"),
                event="restored", note="restored from the trash")
    kb.append_event(**back)
    state[ref] = back
    return f"restored -> {back['pile']}"


def delete_forever(kb, state, ref):
    """Erase a tender in the trash from the knowledge base. One "deleted"
    line is kept so the next run does not read the tender again."""
    ev = state.get(ref)
    if not ev or ev["status"] != "trashed":
        return "skip: only a tender in the trash can be deleted"
    kb.erase(ref)
    kb.append_event(reference=ref, run_id="", pub_date=ev["pub_date"],
                    event="deleted", status="deleted", pile="none", score=0,
                    observations=0, note="deleted by the auditor")
    state[ref] = {**ev, "status": "deleted", "pile": "none"}
    return "deleted"


def feedback(a):
    """Apply the auditor's verdicts from feedback.csv (the latest on a tender
    counts)."""
    kb = KB(a.group)
    state = kb.state()
    applied = skipped = 0
    with io.open(kb.fb, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    latest = {(r.get("reference") or "").strip(): r for r in rows}
    for ref, fb in latest.items():
        verdict = (fb.get("verdict") or "").strip().lower()
        said = apply_verdict(kb, state, ref, verdict, fb.get("note") or "")
        if said == "already applied":
            continue
        skipped += said.startswith("skip")
        applied += not said.startswith("skip")
        print(f"  {ref}: {said}")
    print(f"feedback: {applied} applied, {skipped} skipped")


def status(a):
    """What the knowledge base holds, by pile and status."""
    kb = KB(a.group)
    state = kb.state()
    c = collections.Counter((e["pile"], e["status"]) for e in state.values())
    print(f"register: {len(state)} tender(s)")
    for (pile, st), n in sorted(c.items()):
        print(f"  {pile:11} {st:15} {n}")


def main():
    """Command line: a run, the verdicts, or the status of one family."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--group", required=True, help="UNSPSC-4 group, e.g. 2510")
    settings.add_args(ap)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--feedback", action="store_true")
    ap.add_argument("--reprocess", nargs="+", metavar="REF",
                    help="run only these tenders again, with today's code and "
                         "settings: references, 'quarantine' or 'all'. "
                         "Tenders the auditor judged are kept as judged")
    a = ap.parse_args()
    if a.status:
        status(a)
    elif a.feedback:
        feedback(a)
    else:
        run(a)


if __name__ == "__main__":
    main()
