"""TenderLens, incremental: each new tender of a family, once, in order.

    python tenderlens.py run --group 2510                 # new tenders, rules only
    python tenderlens.py run --group 2510 --agent --m3-agent --m4-checks
    python tenderlens.py run --group 2510 --status
    python tenderlens.py run --group 2510 --feedback      # apply the auditor's verdicts
    python tenderlens.py run --group 2510 --reprocess REF # one tender again

One tender alone, every component's reasoning: python tenderlens.py tender <ref>.

HOW A RUN WORKS
  Tenders to check = notices of the family not yet in the register, plus
  those registered still open, with no award found, or without documents
  whose text has since been extracted. Each is first GATED, cheaply, from
  the notice, the award file and the list of extracted files
  (one_tender.gate): only an AWARDED tender WITH DOCUMENTS is processed.
  The others are only recorded - not an audit case, still open, no
  documents, or award not found (that list, award_not_found.jsonl, is for
  the auditor to check by hand, with the brand names the rules find
  required). The tenders to process go in publication-date order; each one
  gets its case (one_tender.run_one), then:
    alert or watch -> QUARANTINE, until the auditor judges it
    close          -> BASE, the family's history
  A family's first run is done with the rules only (free): its past tenders.
  Every later run reads the new tenders with the agents (pipeline/update.py).

STORAGE  knowledge/kb/<group>/  - append-only, so a crash loses at most the
  tender being processed:
    register.csv      one event per line; a tender's state = its last event.
                      pile = base | quarantine | none | trash
    cases.jsonl       every case as built, one JSON line, tagged run_id and
                      batch; written BEFORE the tender's register event, so
                      a crash never leaves a tender processed without its
                      case. The case that counts is the one whose run_id is
                      the tender's in the register.
    feedback.csv      the auditor's verdicts: reference, verdict, note
                        clean     -> back to the base
                        confirmed -> stays out; a real case
    award_not_found.jsonl  tenders closed with documents but no award
    batches/<stamp>_settings.json  what each run was asked to do

  Moving a tender (a verdict, the trash) is one appended line, never a
  rewrite. TRASH: the auditor can take a tender out (pile = trash): it
  leaves the queues and runs skip it. Restore appends the line it had
  before. Delete forever is the one rewrite: the tender's lines are erased,
  and one "deleted" line stays so the next run does not read it again.
"""


import argparse
import collections
import csv
import io
import json
import os
import re
import sys
import time

from agents import m1_screener
from agents import m2_spec_auditor
from tools import documents
from pipeline import one_tender
from pipeline import settings
from pipeline.settings import Settings
from tools import paths

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# "observations" (requirements counted for level 2, removed 2026-11-30) is
# kept as a column so the registers already written stay readable.
REG_COLS = ["at", "reference", "run_id", "pub_date", "event", "status",
            "pile", "score", "observations", "note"]
FB_COLS = ["reference", "verdict", "note", "reviewer", "date"]
QUARANTINE_ROUTES = {"alert", "watch"}
RECHECK = {"still_open", "award_not_found"}     # gated again on every run
# A tender the auditor took out: in the trash, or deleted for good. Runs,
# queues and verdicts leave it alone.
GONE = {"trashed", "deleted"}
PROGRESS = "TENDERLENS_PROGRESS"   # set by the update: print progress lines
# Each case goes to cases.jsonl BEFORE its register event, so a crash never
# leaves a tender registered as done with no case anywhere (the next run
# would skip it).


# ------------------------------------------------------------------ storage
class KB:
    def __init__(self, group, root=paths.KB):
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
        ev.setdefault("at", time.strftime("%Y-%m-%d %H:%M:%S"))
        with io.open(self.reg, "a", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=REG_COLS,
                           extrasaction="ignore").writerow(ev)

    def append_case(self, run_id, batch, case):
        line = json.dumps({"run_id": run_id, "batch": batch, "case": case},
                          ensure_ascii=False, default=str)
        # A line cut by a crash has no newline; without this the next case
        # would be glued onto it and lost with it.
        cut = False
        if os.path.exists(self.case_log) and os.path.getsize(self.case_log):
            with io.open(self.case_log, "rb") as f:
                f.seek(-1, os.SEEK_END)
                cut = f.read(1) != b"\n"
        with io.open(self.case_log, "a", encoding="utf-8") as f:
            f.write(("\n" if cut else "") + line + "\n")

    def append_unawarded(self, entry):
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
                        pass             # a cut line stays as it was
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


# ----------------------------------------------------------- per-tender work
def notice_meta(row):
    raw = row.get(m1_screener.C_UNSPSC) or ""
    code = ""
    for t in re.split(r"[\r\n,;|\s]+", raw):
        d = re.sub(r"\D", "", t)
        if len(d) >= 4:
            code = d
            break
    return code[:8], (row.get(m1_screener.C_PUB) or "").strip()[:10]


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


# ------------------------------------------------------------------ commands
def todo_list(notices, group, state):
    todo = []
    for ref in one_tender.select(notices, group):
        ev = state.get(ref)
        if ev and not ((ev["status"] == "no_documents"
                        and documents.tender_documents(ref))
                       or ev["status"] in RECHECK):
            continue
        _, date = notice_meta(notices[ref])
        todo.append((date or "9999", ref))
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
            out.append((notice_meta(notices[ref])[1] or "9999", ref))
    if skipped:
        print(f"  not re-run - judged by the auditor: {', '.join(skipped)}")
    if unknown:
        print(f"  not in category {group}: {', '.join(unknown)}")
    if gone:
        print(f"  not re-run - in the trash or deleted: {', '.join(gone)}")
    return [ref for _, ref in sorted(out)]


def run(a):
    kb = KB(a.group, a.kb_root)
    s = Settings.from_args(a)
    notices, wstats, graph = one_tender.load_shared()
    if graph is None:
        sys.exit("the award file selects the tenders to process: run "
                 "python tenderlens.py awards --fetch first")
    state = kb.state()
    if a.reprocess:
        # Only the tenders named: new ones wait for a plain run, so re-running
        # one tender (with the agents, say) touches nothing else.
        todo = reprocess_list(kb, notices, a.group, state, a.reprocess)
        print(f"  re-run: {len(todo)} tender(s)")
    else:
        todo = todo_list(notices, a.group, state)
    if a.limit:
        todo = todo[:a.limit]
    n_base = sum(1 for e in state.values() if e["pile"] == "base")
    print(f"knowledge base: {n_base} tender(s) in base, "
          f"{sum(1 for e in state.values() if e['pile'] == 'quarantine')} "
          f"in quarantine | tenders to check: {len(todo)}")
    if not todo:
        return

    stamp = time.strftime("%Y%m%d-%H%M%S")
    # The batch's settings, written before any tender: every case and event
    # carries the stamp, so what produced it can always be told.
    with io.open(os.path.join(kb.batches, f"{stamp}_settings.json"), "w",
                 encoding="utf-8") as f:
        json.dump({"stamp": stamp, "argv": sys.argv[1:],
                   "settings": {k: v for k, v in vars(a).items()
                                if isinstance(v, (str, int, float, bool,
                                                  list, type(None)))},
                   "reprocessed": list(a.reprocess or [])},
                  f, indent=1)
    cases, piles, gated = [], collections.Counter(), collections.Counter()
    # Called by the update: one line per tender read, so the auditor's page
    # can say "reading tender 3 of 9" (gating is cheap: no text is read).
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
                continue                 # unchanged since the last run
            if verdict == "award_not_found":
                kb.append_unawarded(unawarded_entry(ref, row, s))
            kb.append_event(reference=ref, run_id=run_id,
                            pub_date=notice_meta(row)[1], event="gated",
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
            # Nothing written for this tender: the next run starts here.
            # Answers already given are cached, so nothing is paid twice.
            print(f"\nstopped at {i}/{len(todo)}: the agents have no model "
                  f"({e}).\n  Run the same command again later (daily quotas "
                  f"reset); it continues from this tender.")
            break
        route = case["route"]
        pile = "quarantine" if route in QUARANTINE_ROUTES else "base"
        case["pile"] = pile
        cases.append(case)
        piles[pile] += 1
        kb.append_case(run_id, stamp, case)         # the case first,
        kb.append_event(reference=ref, run_id=run_id,   # then the event
                        pub_date=notice_meta(row)[1], event="processed",
                        status=route, pile=pile, score=case["score"],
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
    kb = KB(a.group, a.kb_root)
    state = kb.state()
    applied = skipped = 0
    with io.open(kb.fb, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    # The latest verdict on a tender is the one that counts.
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
    kb = KB(a.group, a.kb_root)
    state = kb.state()
    c = collections.Counter((e["pile"], e["status"]) for e in state.values())
    print(f"register: {len(state)} tender(s)")
    for (pile, st), n in sorted(c.items()):
        print(f"  {pile:11} {st:15} {n}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--group", required=True, help="UNSPSC-4 group, e.g. 2510")
    ap.add_argument("--limit", type=int, default=0)
    settings.add_args(ap)
    ap.add_argument("--kb-root", default=paths.KB,
                    help="where knowledge bases live (one folder per group)")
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
