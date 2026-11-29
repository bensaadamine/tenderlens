"""UPDATE - download the latest data and run the new tenders, in one command.

    python tenderlens.py update                   # every category with a knowledge base
    python tenderlens.py update --groups 2510
    python tenderlens.py update --groups 4014 --no-download   # start a new category
    python tenderlens.py update --rules-only      # steps 4-5 without the agents (0 tokens)
    python tenderlens.py update --no-splits       # skip step 5

Steps, in order; the update stops at the first one that fails:
  1. download the notice and award files again (CanadaBuys republishes each in
     full every day; skipped when both were already downloaded today). Each
     goes to a new file first and replaces the old one only if it looks
     complete, so a broken download changes nothing. The replaced file is
     kept in data/previous/.
  2. download the documents of the groups' tenders (files already on disk are
     skipped, so only new tenders' documents are fetched)
  3. extract their text (text already extracted is reused)
  4. run each group: only tenders not yet in its knowledge base are processed,
     oldest first (pipeline/stream.py). A group with no knowledge base is
     installed first: its oldest 70% of tenders, rules only (0 tokens). New
     tenders get the hybrid chain: the M2 and M3 agents and M4's checks (the
     model's daily quota: a run that spends it stops, the next resumes);
     --rules-only leaves the agents out.
  5. look for split purchases in the fresh award file, every goods category
     (agents/split_agent.py): the rules find the groups, the agent judges
     only the groups it has not judged yet (--rules-only: the rules alone).
     A group the agent cannot judge (no model) keeps the rules' verdict.

Each step prints "@@ <step> <state> <text>" lines: the auditor's page draws
them as a track (grey, yellow, green, red). A step that fails stops the
update; when the model's quota is spent, the page offers to go on with the
rules only. Needs the network (Windows).
"""

import argparse
import os
import re
import subprocess
import sys
import time

from agents.m1_screener import C_REF, TENDERS
from agents.m3_investigator import AWARDS, AWARDS_URL, fetch
from pipeline.stream import PROGRESS, known_groups
from prepare.profile_tenders import FEED

PREVIOUS = "data/previous"


def refresh(path, url):
    """Download url as path's replacement. Kept only if its header has the
    reference column and it is at least 90% of the old file's size: the feed
    is republished in full, so it only grows."""
    new = path + ".new"
    if os.path.exists(new):
        os.remove(new)            # fetch() skips a file that is already there
    fetch(new, url)
    with open(new, encoding="utf-8-sig", errors="replace") as f:
        header = f.readline()
    old_size = os.path.getsize(path) if os.path.exists(path) else 0
    if C_REF not in header or os.path.getsize(new) < 0.9 * old_size:
        sys.exit(f"{url}: the download looks incomplete - {path} kept as it "
                 f"was ({new} left to inspect)")
    if old_size:
        os.makedirs(PREVIOUS, exist_ok=True)
        os.replace(path, os.path.join(PREVIOUS, os.path.basename(path)))
    os.replace(new, path)
    print(f"  {path} updated")


# --------------------------------------------------- progress for the page
# The update prints one line per step event, "@@ <step> <state> <text>", which
# the auditor's page turns into a track (interface/jobs.py). States: start,
# progress, done, fail. Every other line is the commands' own output.
QUOTA_DOWN = "the agents have no model"


def mark(step_id, state, text=""):
    print(f"@@ {step_id} {state} {text}".rstrip(), flush=True)


def call(*args):
    """One existing command in its own process, as typed by hand; its output
    is passed on as it comes. Returns (exit code, its lines). Its progress
    lines ("@@ progress 3 9") are handed to `on_progress`."""
    print("\n>>> python tenderlens.py " + " ".join(args), flush=True)
    proc = subprocess.Popen(
        [sys.executable, "tenderlens.py", *args], stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace", env=dict(os.environ, PYTHONUNBUFFERED="1",
                                   PYTHONIOENCODING="utf-8", **{PROGRESS: "1"}))
    lines = []
    for line in proc.stdout:
        line = line.rstrip("\n")
        lines.append(line)
        if line.startswith("@@ progress ") and call.on_progress:
            call.on_progress(*line.split()[2:4])
        else:
            print(line, flush=True)
    return proc.wait(), lines


call.on_progress = None


def last_words(lines):
    """The last line a failed command printed, for the page."""
    said = [l.strip() for l in lines if l.strip()]
    return said[-1][:200] if said else "no output"


RE_BATCH = re.compile(r"batch \S+: (\d+) tender\(s\) - (\d+) alert, "
                      r"(\d+) watch, (\d+) close")


def family_result(lines):
    """A family run's output -> one plain sentence."""
    for line in lines:
        m = RE_BATCH.search(line)
        if m:
            n, alert, watch, close = map(int, m.groups())
            parts = [f"{k} {w}" for k, w in ((alert, "alert"), (watch, "watch"),
                                             (close, "closed")) if k]
            return (f"{n} new tender{'s' if n != 1 else ''} read: "
                    + ", ".join(parts))
    return "no new tender"


def downloaded_today(*paths):
    today = time.strftime("%Y-%m-%d")
    return all(os.path.exists(p) and time.strftime(
        "%Y-%m-%d", time.localtime(os.path.getmtime(p))) == today
        for p in paths)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--groups", default="",
                    help="UNSPSC-4 groups, comma separated (default: every "
                         "category that has a knowledge base)")
    ap.add_argument("--no-download", action="store_true",
                    help="skip step 1: use the notice and award files on disk")
    ap.add_argument("--rules-only", action="store_true",
                    help="new tenders without the agents (default: --agent "
                         "--m3-agent --m4-checks, which use the daily quota)")
    ap.add_argument("--no-splits", action="store_true",
                    help="skip step 5, the split-purchase check")
    a = ap.parse_args()
    groups = ([g.strip() for g in a.groups.split(",") if g.strip()]
              or known_groups())
    if not groups:
        sys.exit("no category yet: name one with --groups")
    plan = (["download", "docs", "text"] + [f"family:{g}" for g in groups]
            + ([] if a.no_splits else ["splits"]))
    mark("plan", "-", ",".join(plan))

    mark("download", "start")
    if a.no_download:
        mark("download", "done", "skipped: the files on disk are used")
    elif downloaded_today(TENDERS, AWARDS):
        mark("download", "done", "already downloaded today")
    else:
        try:
            refresh(TENDERS, FEED)
            refresh(AWARDS, AWARDS_URL)
        except (Exception, SystemExit) as e:
            mark("download", "fail", f"CanadaBuys could not be downloaded: "
                                     f"{str(e)[:160]}")
            return 1
        mark("download", "done", "notices and awards downloaded")

    for step_id, args, done in (
            ("docs", ("prepare", "docs", "--only", ",".join(groups),
                      "--per-cat", "0"), "new tenders' documents downloaded"),
            ("text", ("prepare", "text"), "text extracted")):
        mark(step_id, "start")
        code, lines = call(*args)
        if code:
            mark(step_id, "fail", last_words(lines))
            return 1
        mark(step_id, "done", done)

    started = known_groups()
    agents = [] if a.rules_only else ["--agent", "--m3-agent", "--m4-checks"]
    for g in groups:
        step_id = f"family:{g}"
        mark(step_id, "start", "rules only" if a.rules_only else "")
        seen = {}

        def on_progress(k, n, s=step_id):
            seen.update(k=int(k), n=int(n))
            mark(s, "progress", f"reading new tender {k} of {n}")
        call.on_progress = on_progress
        if g not in started:
            mark(step_id, "progress", "starting its knowledge base: the "
                                      "oldest 70%, rules only")
            code, lines = call("run", "--group", g, "--online", "--install")
            if code:
                mark(step_id, "fail", last_words(lines))
                return 1
        code, lines = call("run", "--group", g, "--online", *agents)
        call.on_progress = None
        if any(QUOTA_DOWN in l for l in lines):
            read = (f" - {seen['k'] - 1} of {seen['n']} new tenders read, "
                    f"the others wait" if seen else "")
            mark(step_id, "fail", "quota: model quota used up" + read)
            return 1
        if code:
            mark(step_id, "fail", last_words(lines))
            return 1
        mark(step_id, "done", family_result(lines))

    if not a.no_splits:
        mark("splits", "start", "rules only" if a.rules_only else "")
        code, lines = call("splits", *([] if a.rules_only else ["--agent"]))
        if code:
            mark("splits", "fail", last_words(lines))
            return 1
        found = next((l.split()[2:5] for l in lines
                      if l.startswith("@@ splits ")), None)
        if not found:
            mark("splits", "done")
        else:
            groups_n, waiting, no_model = map(int, found)
            text = (f"{groups_n} groups, {waiting} possible split"
                    f"{'s' if waiting != 1 else ''} to decide")
            if no_model:
                mark("splits", "fail", f"quota: model quota used up - {text}; "
                                       f"{no_model} new group(s) judged by "
                                       f"the rules only")
                return 1
            mark("splits", "done", text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
