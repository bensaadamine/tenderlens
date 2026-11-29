"""TenderLens, incremental: one tender at a time against a growing knowledge base.

    python tenderlens.py run --group 2510 --install       # start a base: oldest 70%, rules only
    python tenderlens.py run --group 2510 --agent         # every new tender, hybrid
    python tenderlens.py run --group 2510 --until 2024-12-31   # simulate an early batch
    python tenderlens.py run --group 2510 --status
    python tenderlens.py run --group 2510 --feedback      # apply the auditor's verdicts
    python tenderlens.py run --group 2510 --export-labels # raw labels for prepare/attribute_map.py
    python tenderlens.py run --group 2510 --queue         # queue of every tender's latest case
    python tenderlens.py run --group 2510 --queue 20261101-103000   # one batch's queue again

One tender alone, every component's reasoning: python tenderlens.py tender <ref>.

HOW A RUN WORKS
  Tenders to check = notices of the group not yet in the register, plus
  those registered still open, with no award found, or without documents
  whose text has since been extracted. Each is first GATED, cheaply, from
  the notice, the award file and the list of extracted files
  (one_tender.gate): only an AWARDED tender WITH DOCUMENTS is processed.
  The others are only recorded - not an audit case (cancelled, RFI, supply
  arrangement), still open, no documents, or award not found: that last
  list (award_not_found.jsonl) is for the inspector to check by hand, with
  the brand names the level-1 rules find required. Open and award-not-found
  tenders are gated again on every run. The tenders to process go in
  PUBLICATION-DATE order. For each one:
    1. extract its numeric requirements (tools/requirements.py: section
       scoping, number parsing, band collapse, unit conversion, restatements)
    2. run the four components, with the BASE as level 2's peers - so a tender
       is compared only with tenders processed before it
    3. alert or watch -> QUARANTINE (kept, never used as peers)
       close          -> BASE (becomes a peer for every later tender)
  The first run is the same loop starting from an empty base. It is the
  INSTALLATION (--install): the oldest 70% of the tenders to process, by
  publication date, rules only (no model, 0 tokens). The rest - and every
  later batch - are the new tenders, run with the agents.

  Medians and spreads are computed on read, so adding a tender to the base
  IS the update. Level 2 stays silent for an attribute until it has 8 peers.

STORAGE  reports/kb/<group>/  - append-only, so a crash loses at most the
  tender being processed:
    observations.csv  every requirement extracted, RAW label, tagged run_id
    register.csv      one event per line; a tender's state = its last event.
                      pile = base | quarantine | none
    award_not_found.jsonl  tenders closed with documents but no award in the
                      award file: the notice's facts and the brand names
                      the rules find required (no model)
    feedback.csv      filled in by the auditor: reference, verdict, note
                        verdict clean     -> back to the base
                        verdict confirmed -> stays out; a real test case
    cases.jsonl       every case as built, one JSON line, tagged run_id and
                      batch; written BEFORE the tender's register event, so
                      a crash never leaves a tender processed without its
                      case. The case that counts is the one whose run_id is
                      the tender's in the register.
    batches/<stamp>_queue.{html,csv,json}  ranked queue of each run,
                      rebuilt from cases.jsonl by --queue STAMP
    current_queue.{html,csv,json}  every tender's latest case, with its
                      current pile (--queue)

  Base and quarantine are two piles decided by the register, not two files:
  moving a tender is one appended line, never a rewrite.

  TRASH  The auditor can move a tender to the trash (pile = trash): one
  appended line. Its requirements leave the base at once (level 2 reads the
  base pile only), it leaves every queue, and runs skip it. Restore appends
  the line it had before. Delete forever is the one rewrite: every line of
  the tender is erased from the files above and the batch queues, and one
  "deleted" line stays in the register so the next run does not read the
  tender again.

  The attribute map is applied ON READ, so labels 05 learns later improve
  the base retroactively. Labels not yet in the map are kept as written.
"""


import argparse
import collections
import csv
import glob
import io
import json
import os
import re
import sys
import time

from tools import level2
from tools import llm
from agents import m1_screener
from agents import m3_investigator
from agents import m2_spec_auditor
from agents import m4_case_builder
from tools import report
from tools import documents
from pipeline import one_tender
from pipeline import settings
from pipeline.settings import Settings

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from tools import requirements

MAP_PATH = "reports/attribute_map.json"
LABELS_RAW = "labels_raw.csv"      # run --export-labels -> prepare labels
OBS_COLS = ["run_id", "reference", "unspsc8", "pub_date", "label",
            "raw_label", "label_src", "comparator", "comp_src", "value",
            "value_text", "unit", "unit_resolved", "dimension", "base_value",
            "base_unit", "value_lo", "value_hi", "base_lo", "base_hi",
            "band_width", "restated", "also_stated_as", "soft_unit",
            "part_number_line", "scope", "file", "line_no", "section",
            "source_line", "context"]
REG_COLS = ["at", "reference", "run_id", "pub_date", "event", "status",
            "pile", "score", "observations", "note"]
FB_COLS = ["reference", "verdict", "note", "reviewer", "date"]
QUARANTINE_ROUTES = {"alert", "watch"}
RECHECK = {"still_open", "award_not_found"}     # gated again on every run
# A tender the auditor took out: in the trash, or deleted for good. Runs,
# queues and verdicts leave it alone.
GONE = {"trashed", "deleted"}
PROGRESS = "TENDERLENS_PROGRESS"   # set by the update: print progress lines
# The installation reads the oldest 70% of the tenders to process; the newest
# 30% play the new tenders, so the platform is tested on tenders it never saw.
INSTALL_SHARE = 0.7
# Each case goes to cases.jsonl BEFORE its register event, so a crash never
# leaves a tender registered as done with no case anywhere (the next run
# would skip it).


# ------------------------------------------------------------------ storage
class KB:
    def __init__(self, group, root="reports/kb"):
        self.dir = os.path.join(root, group)
        self.obs = os.path.join(self.dir, "observations.csv")
        self.reg = os.path.join(self.dir, "register.csv")
        self.fb = os.path.join(self.dir, "feedback.csv")
        self.case_log = os.path.join(self.dir, "cases.jsonl")
        self.unawarded = os.path.join(self.dir, "award_not_found.jsonl")
        self.batches = os.path.join(self.dir, "batches")
        os.makedirs(self.batches, exist_ok=True)
        for path, cols in ((self.obs, OBS_COLS), (self.reg, REG_COLS),
                           (self.fb, FB_COLS)):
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

    def append_obs(self, rows):
        with io.open(self.obs, "a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=OBS_COLS, extrasaction="ignore")
            for r in rows:
                w.writerow(r)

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
        files and batch queues. Each file is written to a copy first and
        swapped in whole, so a crash leaves the old file or the new one."""
        for path, cols in ((self.obs, OBS_COLS), (self.reg, REG_COLS),
                           (self.fb, FB_COLS)):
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
        queues = glob.glob(os.path.join(self.batches, "*_queue.json")) + [
            os.path.join(self.dir, "current_queue.json")]
        for path in queues:
            if not os.path.exists(path):
                continue
            with io.open(path, encoding="utf-8") as f:
                q = json.load(f)
            cases = [c for c in q["cases"] if c["reference"] != ref]
            if len(cases) != len(q["cases"]):
                q["meta"]["tenders"] = len(cases)
                report.write_outputs(cases, q["meta"], path[:-len(".json")])

    def observations(self, state, pile):
        """Current-run rows of every tender now in `pile`, raw labels."""
        keep = {ref: ev["run_id"] for ref, ev in state.items()
                if ev["pile"] == pile}
        out = collections.defaultdict(list)
        with io.open(self.obs, encoding="utf-8", errors="replace",
                     newline="") as f:
            for r in csv.DictReader(f):
                if keep.get(r["reference"]) == r["run_id"]:
                    out[r["reference"]].append(r)
        return out


def known_groups(root="reports/kb"):
    """Every category that already has a knowledge base."""
    if not os.path.isdir(root):
        return []
    return sorted(g for g in os.listdir(root)
                  if os.path.exists(os.path.join(root, g, "register.csv")))


# ----------------------------------------------------------- per-tender work
def load_map(path=MAP_PATH):
    if not os.path.exists(path):
        print(f"  no {path} - labels used as written")
        return {}
    with io.open(path, encoding="utf-8") as f:
        m = json.load(f)
    return m.get("map", m)


def _text(v):
    """What csv would store - so a fresh row and a re-read row are identical."""
    return "" if v is None else str(v)


def notice_meta(row):
    raw = row.get(m1_screener.C_UNSPSC) or ""
    code = ""
    for t in re.split(r"[\r\n,;|\s]+", raw):
        d = re.sub(r"\D", "", t)
        if len(d) >= 4:
            code = d
            break
    return code[:8], (row.get(m1_screener.C_PUB) or "").strip()[:10]


def extract_tender(ref, row, group, run_id, level2_on=True):
    """Raw observations for one tender (tools/requirements.py).
    Level 2 off: the documents only, no observation."""
    docs = documents.tender_documents(ref)
    if not level2_on:
        return docs, []
    rows = []
    for d in docs:
        got = requirements.extract(d["text"])
        for r in got:
            r["reference"] = ref
            r["file"] = f"{ref}__{d['document']}.txt"
        rows.extend(got)
    if rows:
        rows, _ = requirements.collapse_bands(rows)
        requirements.convert_units(rows)
        rows, _ = requirements.fold_restatements(rows)
    u8, date = notice_meta(row)
    out = []
    for r in rows:
        r["unspsc8"] = u8 or group
        r["pub_date"] = date
        r["run_id"] = run_id
        out.append({c: _text(r.get(c)) for c in OBS_COLS})
    return docs, out


def unawarded_entry(ref, row, s):
    """What the "Award not found" list shows for a tender: the notice's
    facts, and the brand names the level-1 rules find required (no model,
    no level 2), so that those can be checked first."""
    m2 = m2_spec_auditor.audit(ref, rows=[], online=s.online, agent=False,
                               title=row.get(m1_screener.C_TITLE) or "",
                               level2_on=False)
    return {"reference": ref, "at": time.strftime("%Y-%m-%d %H:%M"),
            "title": (row.get(m1_screener.C_TITLE) or "").strip(),
            "buyer": (row.get(m1_screener.C_ENTITY) or "").strip(),
            "published": (row.get(m1_screener.C_PUB) or "")[:10],
            "closing": (row.get(m1_screener.C_CLOSE) or "")[:10],
            "brands": [n["name"] for n in m2.get("names") or []
                       if n.get("result") == "finding"]}


def comparable(rows, amap):
    """Raw rows of ONE tender -> level-2 rows: map, drop 'unknown', dedup."""
    out = []
    for r in rows:
        r = dict(r)
        canon = amap.get(r["label"])
        if canon == "unknown":
            continue
        if canon:
            r["label"] = canon
        out.append(r)
    out = requirements.dedup(out, 8)
    return level2.prepare(out)


def base_rows(kb, state, amap, level2_on=True, until=None):
    """Level-2 rows of the tenders now in the base; with `until`, only those
    published by then."""
    if not level2_on:
        return []
    rows = []
    for ref, rs in kb.observations(state, "base").items():
        if until and state[ref]["pub_date"] > until:
            continue
        rows.extend(comparable(rs, amap))
    return rows


def installation(kb):
    """(stamps of the batches that installed the base, last publication date
    they read) - from the batches' settings (run --install)."""
    stamps, until = set(), None
    for path in glob.glob(os.path.join(kb.batches, "*_settings.json")):
        with io.open(path, encoding="utf-8") as f:
            st = json.load(f).get("settings", {})
        if st.get("install"):
            stamps.add(os.path.basename(path)[:15])
            until = st.get("until")
    return stamps, until


_bases = {}


def peers_for(ref, row, frozen=False, root="reports/kb"):
    """Level-2 rows for one tender judged outside a run (`tender`, the demo,
    the evaluations): the base of its group, without the tender itself, plus
    the tender's own rows. frozen=True keeps only the installation's tenders,
    so an evaluation gives the same numbers whatever was run since."""
    group = m3_investigator.first_unspsc4(row.get(m1_screener.C_UNSPSC))
    amap = load_map()
    if (group, frozen) not in _bases:
        rows = []
        if group in known_groups(root):
            kb = KB(group, root)
            until = installation(kb)[1] if frozen else None
            rows = base_rows(kb, kb.state(), amap, until=until)
        _bases[group, frozen] = rows
    _, raw = extract_tender(ref, row, group, "outside-a-run")
    return ([r for r in _bases[group, frozen] if r["reference"] != ref]
            + comparable(raw, amap))


def with_peers(shared, ref, frozen=False):
    """one_tender.load_shared's data, with this tender's level-2 peers."""
    notices, wstats, _, graph = shared
    return notices, wstats, peers_for(ref, notices[ref], frozen), graph


# ------------------------------------------------------------------ commands
def install_cut(notices, group, graph):
    """Last publication date of the installation: the oldest INSTALL_SHARE
    of the tenders to process (awarded, with documents). A cut by date, never
    at random: the base must hold only tenders older than the new ones."""
    dates = sorted(notice_meta(notices[ref])[1] or "9999"
                   for ref in one_tender.select(notices, group)
                   if one_tender.gate(ref, notices[ref], graph)[0] == "process")
    if not dates:
        sys.exit(f"{group}: no awarded tender with documents to install")
    return dates[max(round(len(dates) * INSTALL_SHARE), 1) - 1]


def todo_list(notices, group, state, until=None):
    todo = []
    for ref in one_tender.select(notices, group):
        ev = state.get(ref)
        if ev and not ((ev["status"] == "no_documents"
                        and documents.tender_documents(ref))
                       or ev["status"] in RECHECK):
            continue
        _, date = notice_meta(notices[ref])
        if until and (not date or date > until):
            continue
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
    amap = load_map()
    notices, wstats, _, graph = one_tender.load_shared()
    if graph is None:
        sys.exit("the award file selects the tenders to process: run "
                 "python tenderlens.py awards --fetch first")
    state = kb.state()
    if a.install:
        if s.agent or s.m3_agent or s.m4_checks:
            sys.exit("--install runs the rules only: drop the agent options")
        if any(e["event"] == "processed" for e in state.values()):
            sys.exit(f"{a.group} already has a knowledge base: --install "
                     f"only starts one")
        a.until = install_cut(notices, a.group, graph)
        print(f"installation: tenders published up to {a.until} (the oldest "
              f"{INSTALL_SHARE:.0%}), rules only")
    if a.reprocess:
        # Only the tenders named: new ones wait for a plain run, so re-running
        # one tender (with the agents, say) touches nothing else.
        todo = reprocess_list(kb, notices, a.group, state, a.reprocess)
        print(f"  re-run: {len(todo)} tender(s)")
    else:
        todo = todo_list(notices, a.group, state, a.until)
    if a.limit:
        todo = todo[:a.limit]
    base = base_rows(kb, state, amap, s.level2)
    n_base = len({r["reference"] for r in base})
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
                   "reprocessed": list(a.reprocess or []),
                   "models": {p["name"]: llm.models_for(p)
                              for p in llm.PROVIDERS}},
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
            base = [r for r in base if r["reference"] != ref]
            gated[verdict] += 1
            continue
        if progress:
            read += 1
            print(f"@@ progress {read} {to_read}", flush=True)
        docs, raw = extract_tender(ref, row, a.group, run_id, s.level2)
        mine = comparable(raw, amap)
        peers = [r for r in base if r["reference"] != ref] + mine
        try:
            case = one_tender.run_one(ref, (notices, wstats, peers, graph),
                                      s)
        except one_tender.AGENT_DOWN as e:
            # Nothing written for this tender: the next run starts here.
            # Answers already given are cached, so nothing is paid twice.
            print(f"\nstopped at {i}/{len(todo)}: the agents have no model "
                  f"({e}).\n  Run the same command again later (daily quotas "
                  f"reset); it continues from this tender.")
            break
        route = case["route"]
        status = route if docs else "no_documents"
        pile = ("quarantine" if route in QUARANTINE_ROUTES
                else "base" if docs else "none")
        case["pile"] = pile
        case["peers_at_time"] = len({r["reference"] for r in base})
        cases.append(case)
        piles[pile] += 1

        kb.append_obs(raw)               # observations first,
        kb.append_case(run_id, stamp, case)   # then the case,
        kb.append_event(reference=ref, run_id=run_id,   # then the event
                        pub_date=notice_meta(row)[1], event="processed",
                        status=status, pile=pile, score=case["score"],
                        observations=len(raw))
        # a re-run tender may leave the base: drop its old rows either way
        base = [r for r in base if r["reference"] != ref] + (
            mine if pile == "base" else [])
        if i % 25 == 0:
            print(f"  {i:4d}/{len(todo)}  base now {len({r['reference'] for r in base})}")

    if gated:
        print("  not processed: " + ", ".join(
            f"{one_tender.GATE[k]} {n}" for k, n in gated.most_common()))
    if not cases:
        if not gated:
            print("  nothing changed: every tender checked is as it was")
        return
    meta = {"scope": f"UNSPSC-4 {a.group}, incremental batch {stamp}",
            "generated": time.strftime("%Y-%m-%d %H:%M"),
            "tenders": len(cases), "awards": graph is not None,
            "agent": a.agent, "m4_checks": a.m4_checks,
            "weights": m4_case_builder.WEIGHTS,
            "alert_at": m4_case_builder.ALERT,
            "watch_at": m4_case_builder.WATCH}
    prefix = os.path.join(kb.batches, f"{stamp}_queue")
    report.write_outputs(cases, meta, prefix)
    routes = collections.Counter(c["route"] for c in cases)
    print(f"\nbatch {stamp}: {len(cases)} tender(s) - "
          f"{routes['alert']} alert, {routes['watch']} watch, "
          f"{routes['close']} close")
    print(f"  -> base {piles['base']}, quarantine {piles['quarantine']}, "
          f"no documents {piles['none']}")
    print(f"  queue: {prefix}.html")


def queue(a):
    """Write a queue from cases.jsonl: one batch (STAMP), or every
    tender's latest case with its current pile ("current")."""
    kb = KB(a.group, a.kb_root)
    logged, bad = kb.cases()
    if bad:
        print(f"  {bad} unreadable line(s) in {kb.case_log} skipped "
              f"(cut by a crash)")
    if a.queue == "current":
        state = kb.state()
        pick = {}
        for e in logged:                 # the case the register points to
            ev = state.get(e["case"]["reference"])
            if (ev and ev["run_id"] == e["run_id"]
                    and ev["status"] not in GONE):
                pick[e["case"]["reference"]] = dict(
                    e["case"], pile=ev["pile"], status=ev["status"])
        cases = list(pick.values())
        prefix = os.path.join(kb.dir, "current_queue")
        scope = f"UNSPSC-4 {a.group}, every tender's latest case"
    else:
        cases = [e["case"] for e in logged if e["batch"] == a.queue]
        prefix = os.path.join(kb.batches, f"{a.queue}_queue")
        scope = f"UNSPSC-4 {a.group}, incremental batch {a.queue}"
    if not cases:
        print(f"no logged case for '{a.queue}' in {kb.case_log}")
        return
    meta = {"scope": scope, "generated": time.strftime("%Y-%m-%d %H:%M"),
            "tenders": len(cases), "rebuilt_from": kb.case_log,
            "weights": m4_case_builder.WEIGHTS,
            "alert_at": m4_case_builder.ALERT,
            "watch_at": m4_case_builder.WATCH}
    report.write_outputs(cases, meta, prefix)
    routes = collections.Counter(c["route"] for c in cases)
    print(f"{len(cases)} case(s): {routes['alert']} alert, "
          f"{routes['watch']} watch, {routes['close']} close")
    print(f"  queue: {prefix}.html")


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
    base = base_rows(kb, state, load_map())
    per_key = collections.defaultdict(set)
    per_fam = collections.defaultdict(set)
    for r in base:
        per_key[r["_key"]].add(r["reference"])
        per_fam[r["_key"][0]].add(r["reference"])
    ready = sorted(((len(v), k) for k, v in per_key.items()
                    if len(v) >= level2.MIN_PEERS), reverse=True)
    print(f"\nbase: {len({r['reference'] for r in base})} tender(s) with "
          f"comparable requirements, {len(per_fam)} peer group(s) "
          f"(UNSPSC-{level2.LEVEL})")
    print(f"  groups with >= {level2.MIN_PEERS} tenders: "
          f"{sum(1 for v in per_fam.values() if len(v) >= level2.MIN_PEERS)}")
    print(f"  attributes that can be judged (>= {level2.MIN_PEERS} peers): "
          f"{len(ready)}")
    for n, (fam, dim, attr) in ready[:15]:
        print(f"    {fam} {attr:28} {n}")


def export_labels(a):
    """Raw rows of the installation's tenders, for prepare/attribute_map.py.
    Only the installation: the label map must not learn from the tenders that
    play the new ones."""
    kb = KB(a.group, a.kb_root)
    state = kb.state()
    until = installation(kb)[1]
    out = os.path.join(kb.dir, LABELS_RAW)
    n = 0
    with io.open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OBS_COLS, extrasaction="ignore")
        w.writeheader()
        for pile in ("base", "quarantine"):
            for ref, rs in kb.observations(state, pile).items():
                if until and state[ref]["pub_date"] > until:
                    continue
                w.writerows(rs)
                n += len(rs)
    print(f"{n:,} rows -> {out}")
    print(f"next: python tenderlens.py prepare labels --group {a.group}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--group", required=True, help="UNSPSC-4 group, e.g. 2510")
    ap.add_argument("--until", help="only tenders published on or before "
                    "this date (YYYY-MM-DD) - to simulate an earlier batch")
    ap.add_argument("--install", action="store_true",
                    help="start the group's knowledge base: the oldest 70%% "
                         "of its tenders, rules only")
    ap.add_argument("--limit", type=int, default=0)
    settings.add_args(ap)
    ap.add_argument("--kb-root", default="reports/kb",
                    help="where knowledge bases live (one folder per group)")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--feedback", action="store_true")
    ap.add_argument("--export-labels", action="store_true")
    ap.add_argument("--reprocess", nargs="+", metavar="REF",
                    help="run only these tenders again, with today's code and "
                         "settings: references, 'quarantine' or 'all'. "
                         "Tenders the auditor judged are kept as judged")
    ap.add_argument("--queue", nargs="?", const="current", metavar="STAMP",
                    help="write a queue from cases.jsonl: every tender's "
                         "latest case (default), or one batch by its stamp")
    a = ap.parse_args()
    if a.status:
        status(a)
    elif a.feedback:
        feedback(a)
    elif a.export_labels:
        export_labels(a)
    elif a.queue:
        queue(a)
    else:
        run(a)


if __name__ == "__main__":
    main()
