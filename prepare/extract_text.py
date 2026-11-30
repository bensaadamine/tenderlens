"""
DOCUMENT TEXT - turn every downloaded tender document into plain text.

Each document in the download manifest becomes one text file, which every
component reads (the agents quote these lines):

    data/text/<unspsc4>/<reference>__<file>.txt

    PDF    its text, page by page (pdfminer). A page with almost no text but
           an image is a scan: it is read by OCR (PyMuPDF draws the page,
           RapidOCR reads it), under a line saying so - OCR can misread or
           glue words, so a quote from it is checked against the PDF.
    Excel  every filled cell of every sheet, one line per row.
    Word   .docx: its paragraphs. (Old .doc files and .zip archives are not
           read: 3 of about 6,000 documents.)

Text already extracted is reused, so a weekly run only reads new documents.

    python tenderlens.py prepare text
    python tenderlens.py prepare text --upgrade   # once: OCR and full Excel
                                                  # for documents read before
    python tenderlens.py prepare text --limit 50  # quick test

(The project's first feasibility study - do these documents carry
specifications at all? - lives in deliverables/crispdm/spec_inspection.py.)
"""


import argparse
import csv
import html
import os
import re
import sys
import zipfile
from tools import paths

csv.field_size_limit(10_000_000)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

MANIFEST = paths.DOCS_MANIFEST
TEXT_DIR = paths.TEXT


# ----------------------------------------------------------- text getters
OCR_MIN_CHARS = 40     # a PDF page with less text than this may be a scan
OCR_MARK = "[page read by OCR - check the words against the PDF]"
SHEET_MARK = "[sheet: "
_ocr = None            # the OCR engine, loaded on first use (False: absent)


def pdf_text(path, max_pages=0):
    """A PDF's text; each page ends with a form feed. Pages with almost no
    text but an image are read by OCR."""
    from pdfminer.high_level import extract_text
    from pdfminer.layout import LAParams
    try:
        text = extract_text(path, maxpages=max_pages or 0,
                            laparams=LAParams(line_margin=0.4,
                                              char_margin=2.0))
    except Exception:              # a damaged file: PyMuPDF repairs many
        import pymupdf
        with pymupdf.open(path) as doc:
            text = "".join(page.get_text() + "\x0c" for page in doc)
        if not text:
            raise ValueError("damaged PDF, no page can be read")
    pages = text.split("\x0c")
    scans = [i for i, p in enumerate(pages[:-1])
             if len(p.strip()) < OCR_MIN_CHARS]
    for i, read in ocr_pages(path, scans).items():
        pages[i] = read
    return "\x0c".join(pages)


def ocr_pages(path, numbers):
    """{page index: its text read by OCR}, for those of `numbers` that hold
    an image (a blank page is left alone). {} without the OCR libraries."""
    global _ocr
    if not numbers or _ocr is False:
        return {}
    try:
        import pymupdf
        if _ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr = RapidOCR()
    except ImportError:
        print("WARNING: no OCR - scanned pages stay empty. "
              "pip install pymupdf rapidocr-onnxruntime")
        _ocr = False
        return {}
    out = {}
    with pymupdf.open(path) as doc:
        for i in numbers:
            if i >= doc.page_count or not doc[i].get_images():
                continue
            lines, _ = _ocr(doc[i].get_pixmap(dpi=200).tobytes("png"))
            if lines:
                out[i] = "\n".join([OCR_MARK] + [ln[1] for ln in lines]) + "\n"
    return out


def page_count(text):
    """Pages of an extracted PDF text (each ends with a form feed)."""
    return text.count("\x0c")


RE_XML_TAG = re.compile(r"<[^>]+>")


def docx_text(path):
    """A .docx is a zip of XML: its paragraphs, headers and footers."""
    out = []
    with zipfile.ZipFile(path) as z:
        for n in sorted(n for n in z.namelist()
                        if re.match(r"word/(document|header\d*|footer\d*)"
                                    r"\.xml$", n)):
            xml = z.read(n).decode("utf-8", "replace")
            xml = re.sub(r"</w:p>|<w:br[^>]*/>", "\n", xml)
            xml = re.sub(r"</w:tc>|<w:tab[^>]*/>", "\t", xml)
            out.append(RE_XML_TAG.sub("", xml))
    return html.unescape("\n".join(out))


def xlsx_text(path):
    """Every filled cell of every sheet, one line per row: "a | b | c"."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    lines = []
    for ws in wb.worksheets:
        lines.append(f"{SHEET_MARK}{ws.title}]")
        for row in ws.iter_rows(values_only=True):
            cells = [str(c).strip() for c in row
                     if c is not None and str(c).strip()]
            if cells:
                lines.append(" | ".join(cells))
    wb.close()
    return "\n".join(lines)


READERS = {"pdf": pdf_text, "docx": docx_text, "xlsx": xlsx_text}


def get_text(path, kind, max_pages=0):
    if kind == "pdf":
        return pdf_text(path, max_pages)
    return READERS[kind](path)


def needs_upgrade(kind, text):
    """Read before OCR and full Excel reading existed: a PDF with a nearly
    empty page and no OCR yet, or an Excel file read as a word list."""
    if kind == "pdf":
        return OCR_MARK not in text and any(
            len(p.strip()) < OCR_MIN_CHARS for p in text.split("\x0c")[:-1])
    return kind == "xlsx" and SHEET_MARK not in text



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
    ap.add_argument("--upgrade", action="store_true",
                    help="read again the documents extracted before OCR and "
                         "full Excel reading (scanned pages, Excel files)")
    args = ap.parse_args()

    want = {k.strip().lower() for k in args.kinds.split(",") if k.strip()}

    docs = load_manifest(args.manifest)
    done = reused = failed = skipped = 0
    for r in docs:
        if args.limit and done + reused + failed >= args.limit:
            break
        kind = (r.get("sniffed") or "").lower()
        if kind not in want or kind not in READERS:
            skipped += 1
            continue
        cache = cache_path(args.text_dir, r)
        if os.path.exists(cache) and not args.refresh:
            with open(cache, encoding="utf-8", errors="replace") as fh:
                if not (args.upgrade and needs_upgrade(kind, fh.read())):
                    reused += 1
                    continue
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        try:
            txt = get_text(r["local_path"], kind, args.max_pages)
        except Exception as e:
            failed += 1
            print(f"  unreadable: {os.path.basename(r['local_path'])} "
                  f"({type(e).__name__}: {str(e)[:100]})")
            continue
        with open(cache, "w", encoding="utf-8") as fh:
            fh.write(txt)
        done += 1
        if done % 25 == 0:
            print(f"  {done:5d} extracted ...")
    print(f"text: {done} extracted, {reused} already done, {failed} "
          f"unreadable, {skipped} skipped (.doc, .zip, other) -> "
          f"{args.text_dir}/")


if __name__ == "__main__":
    main()
