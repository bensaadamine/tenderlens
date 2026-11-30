"""
DOCUMENT TEXT - turn every downloaded tender document into plain text.

Each PDF, .docx or .xlsx in the download manifest becomes one text file,
which every component reads (the agents quote these lines):

    reports/text/<unspsc4>/<reference>__<file>.txt

Text already extracted is reused, so a weekly run only reads new documents.
PDF text comes from pdfminer.six (pure Python); .docx and .xlsx are read with
the stdlib zipfile module.

    python tenderlens.py prepare text
    python tenderlens.py prepare text --limit 50     # quick test
    python tenderlens.py prepare text --refresh      # extract everything again

(The project's first feasibility study - do these documents carry
specifications at all? - lives in deliverables/crispdm/spec_inspection.py.)
"""


import argparse
import csv
import os
import re
import sys
import zipfile

csv.field_size_limit(10_000_000)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

MANIFEST = "reports/docs_manifest.csv"
TEXT_DIR = "reports/text"


# ----------------------------------------------------------- text getters
def pdf_text(path, max_pages):
    from pdfminer.high_level import extract_text
    from pdfminer.layout import LAParams
    return extract_text(path, maxpages=max_pages or 0,
                        laparams=LAParams(line_margin=0.4, char_margin=2.0))


def pdf_pages(path):
    try:
        with open(path, "rb") as f:
            blob = f.read()
        n = blob.count(b"/Type /Page") + blob.count(b"/Type/Page")
        n -= blob.count(b"/Type /Pages") + blob.count(b"/Type/Pages")
        return max(n, 0)
    except Exception:
        return 0


def _save_pages(cache, pages):
    try:
        with open(cache + ".pages", "w") as fh:
            fh.write(str(pages))
    except OSError:
        pass


def cached_pages(cache, path):
    """Page count stored beside the cached text, so a re-run stops reading
    every PDF's bytes again. Missing -> count once and store."""
    try:
        with open(cache + ".pages") as fh:
            return int(fh.read().strip() or 0)
    except (OSError, ValueError):
        n = pdf_pages(path)
        _save_pages(cache, n)
        return n


RE_XML_TAG = re.compile(r"<[^>]+>")


def docx_text(path):
    """stdlib only: a .docx is a zip of XML."""
    out = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist()
                 if n == "word/document.xml"
                 or re.match(r"word/(header|footer)\d*\.xml$", n)]
        for n in sorted(names):
            xml = z.read(n).decode("utf-8", "replace")
            xml = re.sub(r"</w:p>", "\n", xml)
            xml = re.sub(r"</w:tc>", "\t", xml)
            xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
            xml = re.sub(r"<w:br[^>]*/>", "\n", xml)
            out.append(RE_XML_TAG.sub("", xml))
    txt = "\n".join(out)
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                 ("&quot;", '"'), ("&apos;", "'")):
        txt = txt.replace(a, b)
    return txt


def xlsx_text(path):
    """Shared strings are enough to see whether a spec table lives here."""
    try:
        with zipfile.ZipFile(path) as z:
            if "xl/sharedStrings.xml" not in z.namelist():
                return ""
            xml = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
        xml = re.sub(r"</si>", "\n", xml)
        return RE_XML_TAG.sub("", xml)
    except Exception:
        return ""


def get_text(path, kind, max_pages):
    if kind == "pdf":
        return pdf_text(path, max_pages), pdf_pages(path)
    if kind == "docx":
        return docx_text(path), 0
    if kind == "xlsx":
        return xlsx_text(path), 0
    raise ValueError(f"no extractor for {kind}")



# ------------------------------------------------------------ the manifest
def load_manifest(path=MANIFEST):
    """The downloaded documents that exist on disk, each once."""
    if not os.path.exists(path):
        sys.exit(f"missing {path} - run prepare/fetch_docs.py first")
    docs = []
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            lp = r.get("local_path") or ""
            if lp:
                # a manifest written on Windows carries backslashes
                lp = lp.replace("\\", os.sep).replace("/", os.sep)
                r["local_path"] = lp
            if not lp or not os.path.exists(lp):
                continue
            docs.append(r)

    seen = set()
    uniq = []
    for r in docs:
        if r["local_path"] in seen:
            continue
        seen.add(r["local_path"])
        uniq.append(r)
    docs = uniq
    print(f"{len(docs):,} downloaded documents in the manifest")
    if not docs:
        sys.exit("No file in the manifest exists on disk - nothing to inspect.\n"
                 "Check that local_path in the manifest matches where the files "
                 "actually are, then re-run. (Nothing was overwritten.)")

    return docs


def cache_path(text_dir, r):
    """Where one document's text is kept."""
    cat = r.get("unspsc4", "")
    name = f"{r.get('reference', '')}__{os.path.basename(r['local_path'])}.txt"
    return os.path.join(text_dir, cat, name[:180])


# ------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="extract the documents' text")
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--text-dir", default=TEXT_DIR)
    ap.add_argument("--max-pages", type=int, default=0,
                    help="pages of each PDF to read; 0 = all. Do not cap this: "
                         "the technical annex sits at the BACK of an RFP, and "
                         "a 40-page cap truncated 18%% of the first run's docs.")
    ap.add_argument("--limit", type=int, default=0,
                    help="stop after N documents (quick smoke test)")
    ap.add_argument("--kinds", default="pdf,docx,xlsx")
    ap.add_argument("--refresh", action="store_true",
                    help="ignore the text already extracted and do it again")
    args = ap.parse_args()

    want = {k.strip().lower() for k in args.kinds.split(",") if k.strip()}
    try:
        import pdfminer  # noqa: F401
        have_pdfminer = True
    except ImportError:
        have_pdfminer = False
        print("WARNING: pdfminer.six is not installed - PDFs will be skipped.")
        print("         pip install pdfminer.six   (pure Python, no DLL)\n")

    docs = load_manifest(args.manifest)
    done = reused = failed = skipped = 0
    for r in docs:
        if args.limit and done + reused + failed >= args.limit:
            break
        kind = (r.get("sniffed") or "").lower()
        if kind not in want or (kind == "pdf" and not have_pdfminer):
            skipped += 1
            continue
        cache = cache_path(args.text_dir, r)
        if os.path.exists(cache) and not args.refresh:
            reused += 1
            continue
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        try:
            txt, pages = get_text(r["local_path"], kind, args.max_pages)
        except Exception as e:
            failed += 1
            print(f"  unreadable: {os.path.basename(r['local_path'])} "
                  f"({type(e).__name__}: {str(e)[:100]})")
            continue
        with open(cache, "w", encoding="utf-8") as fh:
            fh.write(txt)
        if kind == "pdf":
            _save_pages(cache, pages)
        done += 1
        if done % 25 == 0:
            print(f"  {done:5d} extracted ...")
    print(f"text: {done} extracted, {reused} already done, {failed} "
          f"unreadable, {skipped} skipped (other formats) -> {args.text_dir}/")


if __name__ == "__main__":
    main()
