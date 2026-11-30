"""
The split-purchase agent against blind labels (tests/split_labels.csv:
group,label, written by a separate agent that saw only the records).

    python tenderlens.py eval splits                    # the rules and the
                                                        # stored agent verdicts
    python tenderlens.py eval splits --agent --redo     # ask the agent again
    python tenderlens.py eval splits --export FILE      # the groups, no verdict,
                                                        # for blind labelling
"""

import argparse
import csv
import io
import os
import sys

from agents import split_agent as sa

LABELS = os.path.join("tests", "split_labels.csv")


def load_labels(path=LABELS):
    with io.open(path, encoding="utf-8", newline="") as f:
        rows = csv.DictReader(l for l in f if not l.startswith("#"))
        return {r["group"]: r["label"].strip().lower() for r in rows}


def scores(rows, labels):
    """One line per judge (rule, agent): right, false splits, missed."""
    out = []
    for who in ("rule", "agent"):
        judged = [r for r in rows if r["group"] in labels and r[who]]
        right = sum(r[who] == labels[r["group"]] for r in judged)
        fa = sum(r[who] == "split" and labels[r["group"]] != "split"
                 for r in judged)
        miss = sum(r[who] != "split" and labels[r["group"]] == "split"
                   for r in judged)
        out.append(f"{who:6s} {right}/{len(judged)} as labelled; "
                   f"false split {fa}; missed split {miss}")
    return out


def export(path):
    """The groups as the labeller sees them: records and history."""
    records = sa.load_records()
    index = sa.Index(records)
    groups = sa.find_groups(records)
    with io.open(path, "w", encoding="utf-8") as f:
        for g in groups:
            f.write(f"## {g['id']}\n{sa.render_group(g)}\n\nHISTORY:\n"
                    f"{index.history(g)}\n\n")
    print(f"{len(groups)} group(s) -> {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--labels", default=LABELS)
    ap.add_argument("--agent", action="store_true")
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--export", help="write the groups, without any verdict")
    a = ap.parse_args()
    if a.export:
        export(a.export)
        return 0
    rows, out_dir = sa.run(agent=a.agent, redo=a.redo)
    text = "\n".join([sa.summary(rows), ""]
                     + scores(rows, load_labels(a.labels)))
    print(text)
    with io.open(os.path.join(out_dir, "summary.txt"), "w",
                 encoding="utf-8") as f:
        f.write(text + "\n")
    print(f"-> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
