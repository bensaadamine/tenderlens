"""Long commands started from the page: one at a time, each in its own
process exactly as if typed by hand (python tenderlens.py ...). The output
goes to knowledge/logs/jobs/<stamp>_<name>.log, which the page shows as it grows.
"""

import os
import re
import subprocess
import sys
import threading
import time
from tools import paths

LOG_DIR = paths.JOBS
_job = {}            # the command started last: id, args, proc


def running():
    return bool(_job) and _job["proc"].poll() is None


def current():
    return _job.get("id") if running() else None


def start(name, args):
    """Start `python tenderlens.py <args>`; its id, or None if a command is
    already running."""
    if running():
        return None
    os.makedirs(LOG_DIR, exist_ok=True)
    job_id = time.strftime("%Y%m%d-%H%M%S") + "_" + name
    log = os.path.join(LOG_DIR, job_id + ".log")
    with open(log, "w", encoding="utf-8") as out:
        out.write("> python tenderlens.py " + " ".join(args) + "\n\n")
        out.flush()
        proc = subprocess.Popen(
            [sys.executable, "tenderlens.py", *args], stdout=out,
            stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONUNBUFFERED="1",
                     PYTHONIOENCODING="utf-8"))
    _job.clear()
    _job.update(id=job_id, args=args, proc=proc)
    threading.Thread(target=_finish, args=(proc, log), daemon=True).start()
    return job_id


def _finish(proc, log):
    code = proc.wait()
    with open(log, "a", encoding="utf-8") as f:
        f.write("\n[finished]\n" if code == 0 else
                f"\n[stopped: exit code {code}]\n")


def stop():
    """Stop the running command and the commands it started."""
    if not running():
        return
    pid = _job["proc"].pid
    if os.name == "nt":       # terminate() would leave its children running
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True)
    else:
        _job["proc"].terminate()


def output(job_id, tail=40000):
    """(the end of a command's output, whether it is still running); None
    for an unknown id."""
    path = os.path.join(LOG_DIR, job_id + ".log")
    if not re.fullmatch(r"[\w-]+", job_id) or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return text[-tail:], current() == job_id


# What a command prints when no model answers (pipeline/stream.py, the split
# agent): the page then offers to go on with the rules only.
MODEL_DOWN = ("the agents have no model", "no verdict: model unavailable")


def model_down(text):
    """Did the command stop, or skip work, because no model answered?"""
    return any(sign in text for sign in MODEL_DOWN)


def args_of(job_id):
    """The arguments a command was started with (its log's first line)."""
    out = output(job_id)
    first = out[0].split("\n", 1)[0] if out else ""
    prefix = "> python tenderlens.py "
    return first[len(prefix):].split() if first.startswith(prefix) else None


def track(text, live):
    """The update's steps, from its "@@ <step> <state> <text>" lines
    (pipeline/update.py): [{"id", "state", "text"}] in order, state one of
    waiting, running, done, fail, not_run. [] for any other command."""
    order, steps = [], {}
    for line in text.splitlines():
        if not line.startswith("@@ "):
            continue
        parts = line[3:].split(" ", 2)
        if len(parts) < 2:
            continue
        sid, state, said = parts[0], parts[1], parts[2] if len(parts) > 2 else ""
        if sid == "plan":
            order = said.split(",")
            steps = {k: {"id": k, "state": "waiting", "text": ""}
                     for k in order}
        elif sid in steps:
            st = steps[sid]
            if state in ("start", "progress"):
                st["state"] = "running"
                st["text"] = said or st["text"]
            elif state in ("done", "fail"):
                st["state"], st["text"] = state, said
    out = [steps[k] for k in order]
    if not live:            # stopped by hand, or it crashed: say so
        for st in out:
            if st["state"] == "running":
                st["state"], st["text"] = "fail", "stopped before the end"
            elif st["state"] == "waiting":
                st["state"] = "not_run"
    return out


def recent(n=8):
    """The last commands started, newest first."""
    if not os.path.isdir(LOG_DIR):
        return []
    return sorted((f[:-4] for f in os.listdir(LOG_DIR) if f.endswith(".log")),
                  reverse=True)[:n]
