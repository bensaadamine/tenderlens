"""
The update's progress, as the auditor's page shows it: the update's steps
with fake commands (no network, no model), and the track the page draws from
its "@@" lines.

    python -m tests.test_update_track
"""

import contextlib
import io
import sys

from interface import jobs
from pipeline import update

FAILS = 0


def check(name, ok):
    global FAILS
    print(("ok   " if ok else "FAIL ") + name)
    FAILS += 0 if ok else 1


def run_update(argv, answers):
    """Run update.main with fake commands: answers maps a command's first
    word(s) to (exit code, lines). Returns (exit code, what it printed)."""
    def fake_call(*args):
        key = " ".join(args[:3]) if args[0] == "run" else args[0]
        code, lines = answers.get(key, (0, []))
        for l in lines:
            if l.startswith("@@ progress ") and update.call.on_progress:
                update.call.on_progress(*l.split()[2:4])
        return code, lines
    real = update.call, update.downloaded_today, update.known_groups, sys.argv
    update.call = fake_call
    update.downloaded_today = lambda *p: True
    update.known_groups = lambda: ["2510", "4110"]
    sys.argv = ["update"] + argv
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = update.main()
    finally:
        (update.call, update.downloaded_today, update.known_groups,
         sys.argv) = real
    return code, out.getvalue()


def states(text, live=False):
    return {s["id"]: (s["state"], s["text"]) for s in jobs.track(text, live)}


def main():
    batch = ["@@ progress 1 2", "@@ progress 2 2",
             "batch 20261129-1: 2 tender(s) - 1 alert, 0 watch, 1 close"]
    code, out = run_update([], {
        "run --group 2510": (0, batch),
        "run --group 4110": (0, ["  nothing changed"]),
        "splits": (0, ["@@ splits 15 3 0"])})
    st = states(out)
    check("all goes well: exit 0", code == 0)
    check("the plan lists every step in order",
          [s["id"] for s in jobs.track(out, False)] ==
          ["download", "docs", "text", "family:2510", "family:4110", "splits"])
    check("download skipped when done today",
          st["download"] == ("done", "already downloaded today"))
    check("a family with new tenders says what came out",
          st["family:2510"] == ("done", "2 new tenders read: 1 alert, 1 closed"))
    check("a family with nothing new", st["family:4110"] ==
          ("done", "no new tender"))
    check("split purchases: groups and those waiting",
          st["splits"] == ("done", "15 groups, 3 possible splits to decide"))

    code, out = run_update(["--groups", "2510,4110"], {
        "run --group 2510": (0, ["@@ progress 1 4", "stopped at 3/9: the "
                                 "agents have no model (429)."])})
    st = states(out)
    check("quota spent: the update stops", code == 1)
    check("quota spent: the family says so",
          st["family:2510"][0] == "fail"
          and st["family:2510"][1].startswith("quota:"))
    check("quota spent: the next steps are not run",
          st["family:4110"][0] == "not_run" and st["splits"][0] == "not_run")

    code, out = run_update(["--groups", "4110", "--rules-only",
                            "--no-splits"], {})
    check("rules only, no split check: the plan has no split step",
          "splits" not in states(out)
          and states(out)["family:4110"] == ("done", "no new tender"))

    code, out = run_update(["--groups", "4110"], {
        "prepare": (1, ["Traceback ...", "ConnectionError: timed out"])})
    st = states(out)
    check("a failed step shows its last line",
          st["docs"] == ("fail", "ConnectionError: timed out"))

    code, out = run_update(["--groups", "4110"], {
        "splits": (0, ["@@ splits 15 2 4"])})
    st = states(out)
    check("splits without a model: a quota problem, rules' verdicts kept",
          st["splits"][0] == "fail" and "4 new group(s) judged by the rules"
          in st["splits"][1])

    live = ("@@ plan - download,docs,family:2510\n@@ download start\n"
            "@@ download done already downloaded today\n@@ docs start\n")
    st = states(live, live=True)
    check("while running: done, running, waiting",
          [v[0] for v in st.values()] == ["done", "running", "waiting"])
    st = states(live, live=False)
    check("stopped by hand: the running step says so",
          st["docs"] == ("fail", "stopped before the end"))
    progress = live + "@@ docs done x\n@@ family:2510 start\n" \
                      "@@ family:2510 progress reading new tender 2 of 5\n"
    check("a family shows its progress",
          states(progress, True)["family:2510"] ==
          ("running", "reading new tender 2 of 5"))

    from interface import app
    check("the page runs the families chosen",
          app.command("update", "hybrid", ["2510"], False) ==
          ["update", "--groups", "2510", "--no-splits"])
    check("and with the rules only",
          app.command("update", "rules", ["2510", "4110"]) ==
          ["update", "--groups", "2510,4110", "--rules-only"])

    print(f"\n{FAILS} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
