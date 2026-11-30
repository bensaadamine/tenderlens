"""
DOCLING PROBE - a measurement, not part of the system: are the brand rules
as good on text read by Docling (prepare/extract_text.docling_text, each
page top to bottom) as on our usual text? For every labelled tender, its
PDFs are read by Docling (kept in results/docling/text/, so a second run is
free; its other documents keep their usual text) and the rules run on both
texts. Compared: the labelled names each finds, the real lock-ins (f), and
how many names are left for the local model.

    python -m tests.docling_probe --limit 3       # a quick try first
    python -m tests.docling_probe                 # the held-out tenders
"""

import argparse
import collections
import glob
import io
import os
import shutil
import time

from prepare.extract_text import docling_text
from tests import m2_eval
from tools import brands, documents, paths

# Where the Docling texts are kept: data/text's layout.
TEXT = os.path.join(paths.DOCLING, "text")


def docling_copy(ref):
    """The tender's texts with its PDFs read by Docling -> seconds spent."""
    spent = 0.0
    for old in glob.glob(os.path.join(paths.TEXT, "*", ref + "__*.txt")):
        new = os.path.join(TEXT, os.path.relpath(old, paths.TEXT))
        if os.path.exists(new):
            continue
        os.makedirs(os.path.dirname(new), exist_ok=True)
        cat, name = os.path.relpath(old, paths.TEXT).split(os.sep)
        pdf = os.path.join(paths.DOCS, cat, ref, name[len(ref) + 2:-4])
        if not pdf.lower().endswith(".pdf") or not os.path.exists(pdf):
            shutil.copy2(old, new)
            continue
        start = time.time()
        text = docling_text(pdf)
        spent += time.time() - start
        with io.open(new, "w", encoding="utf-8") as f:
            f.write(text)
    return spent


def where(l1, name):
    """What the rules did with a labelled name: open, cleared, or not a
    candidate."""
    key = name.lower()
    for part, said in (("unresolved", "open"), ("ok", "cleared")):
        for r in l1.get(part, []):
            b = r["brand"].lower()
            if key in b or b in key:
                return said
    return "not a candidate"


def main():
    """Command line: the rules on both texts, for the labelled tenders."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--split", default="holdout",
                    choices=["holdout", "sample", "tuning", "all"])
    ap.add_argument("--limit", type=int, default=0, help="first N tenders")
    a = ap.parse_args()
    by_ref = collections.OrderedDict()
    for lab in m2_eval.load_labels(a.split):
        by_ref.setdefault(lab["reference"], []).append(lab)
    if a.limit:
        by_ref = collections.OrderedDict(list(by_ref.items())[:a.limit])
    usual = brands.tender_documents
    tally, left, seconds = collections.Counter(), {"usual": 0, "docling": 0}, 0.0
    for ref, labs in by_ref.items():
        seconds += docling_copy(ref)
        brands.tender_documents = usual
        old = brands.brands_without_equivalent(ref)
        brands.tender_documents = lambda r: documents.tender_documents(r, TEXT)
        new = brands.brands_without_equivalent(ref)
        brands.tender_documents = usual
        left["usual"] += len(old.get("unresolved", []))
        left["docling"] += len(new.get("unresolved", []))
        for lab in labs:
            u, d = where(old, lab["name"]), where(new, lab["name"])
            kind = "lock-in" if lab["letter"] == "f" else "other"
            tally[kind, "usual", u] += 1
            tally[kind, "docling", d] += 1
            print(f"  {ref:20} {lab['name'][:26]:26} {lab['letter']}  usual "
                  f"{u:16} docling {d}")
    out = [f"Docling probe - {a.split}, {len(by_ref)} tenders, "
           f"{seconds:.0f} s reading PDFs now (kept texts count 0)", ""]
    for who in ("usual", "docling"):
        for kind in ("lock-in", "other"):
            c = {k[2]: v for k, v in tally.items() if k[:2] == (kind, who)}
            out.append(f"{who:8} {kind:8} " + ", ".join(
                f"{k} {v}" for k, v in sorted(c.items())))
        out.append(f"{who:8} names left for the local model: {left[who]}")
    out.append("\nGood: every lock-in open (none cleared or missed), and no "
               "more names left than usual.")
    text = "\n".join(out)
    os.makedirs(paths.DOCLING, exist_ok=True)
    with io.open(os.path.join(paths.DOCLING, f"summary_{a.split}.txt"), "w",
                 encoding="utf-8") as f:
        f.write(text + "\n")
    print("\n" + text)


if __name__ == "__main__":
    main()
