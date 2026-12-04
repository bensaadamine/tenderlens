"""
DOCUMENT TEXT - every downloaded tender document becomes one text file,
data/text/<family>/<reference>__<file>.txt, which every component reads
(the agents quote its lines).

    New PDF   Docling: each page top to bottom by the position of its
              blocks, headings marked "#", a table as one cell per line
              between [table] and [end of table], long paragraphs cut at
              their sentence ends.
    Backup    pdfminer, page by page; a page that is only an image is read
              by OCR. Used when Docling is absent or fails, and kept for
              every PDF read before Docling (saved answers and quotes rest
              on those texts).
    Excel     every filled cell, one line per row.   Word: its paragraphs.

A text already extracted is reused: a weekly run reads only new documents.

    python tenderlens.py prepare text [--limit 50]
    python tenderlens.py prepare text --docling cb-461-49881165
"""


import argparse
import csv
import html
import os
import re
import shutil
import sys
import zipfile
from tools import paths
from tools.documents import DOCLING_MARK, TABLE_END, TABLE_START

csv.field_size_limit(10_000_000)

# the list of downloaded documents
MANIFEST = paths.DOCS_MANIFEST
# where the texts go
TEXT_DIR = paths.TEXT


# ------------------------------------------------- 1. Docling, for new PDFs
# Docling's reader, made once (its models load slowly).
_DOCLING = []

# A sentence end inside a long paragraph: the brand rules read short lines.
RE_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+(?=[A-Z(\"'])")

# Paragraphs longer than this are cut at their sentence ends.
LONGEST_LINE = 200


def docling_text(path):
    """A PDF read by Docling, each page from top to bottom (the position of
    each block on the page, not Docling's reading order): a first line
    saying so, a blank line after each block, each page ending with a form
    feed (as pdf_text)."""
    if not _DOCLING:
        from docling.document_converter import DocumentConverter
        _DOCLING.append(DocumentConverter())
    doc = _DOCLING[0].convert(path).document
    pages = {n: [] for n in doc.pages}
    for item, _level in doc.iterate_items():
        for p in (getattr(item, "prov", None) or [])[:1]:
            height = doc.pages[p.page_no].size.height
            top = p.bbox.to_top_left_origin(height).t
            pages.setdefault(p.page_no, []).append((top, _block_lines(item)))
    out = [DOCLING_MARK]
    for n in sorted(pages):
        for _top, lines in sorted(pages[n], key=lambda b: b[0]):
            out += lines + [""]
        out.append("\f")
    return "\n".join(out)


def _block_lines(item):
    """One block Docling found, as our lines: a heading starts with #, a
    table gives one cell per line between its start and end marks, a long
    paragraph is cut at its sentence ends."""
    from docling_core.types.doc import DocItemLabel
    cells = getattr(getattr(item, "data", None), "table_cells", None)
    if cells is not None:
        cells = sorted(cells, key=lambda c: (c.start_row_offset_idx,
                                             c.start_col_offset_idx))
        return ([TABLE_START]
                + [" ".join(c.text.split()) for c in cells if c.text.strip()]
                + [TABLE_END])
    text = " ".join((getattr(item, "text", "") or "").split())
    if not text:
        return []
    if item.label in (DocItemLabel.SECTION_HEADER, DocItemLabel.TITLE):
        return ["# " + text]
    return RE_SENTENCE_END.split(text) if len(text) > LONGEST_LINE else [text]


# ------------------- 2. The usual readers: Word, Excel, and PDFs (backup)
# A PDF page with less text than this may be a scan.
OCR_MIN_CHARS = 40
# The line above a page read by OCR.
OCR_MARK = "[page read by OCR - check the words against the PDF]"
# The line opening each Excel sheet.
SHEET_MARK = "[sheet: "
# The OCR engine, loaded on first use (False: not installed).
_ocr = None


def pdf_text(path):
    """A PDF's text; each page ends with a form feed. Pages with almost no
    text but an image are read by OCR."""
    from pdfminer.high_level import extract_text
    from pdfminer.layout import LAParams
    try:
        text = extract_text(path, laparams=LAParams(line_margin=0.4,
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


# An XML tag in a Word file.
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


# The usual reader of each kind of document.
READERS = {"pdf": pdf_text, "docx": docx_text, "xlsx": xlsx_text}


def get_text(path, kind):
    """One document's text, read the usual way for its kind."""
    return READERS[kind](path)


# ------------------------------------------------- 3. Which reader, where
# Set when Docling turns out not to be installed: no more tries this run.
_no_docling = []


def read_document(path, kind, first_time):
    """One document's text: Docling for a PDF read for the first time, the
    usual reader otherwise or when Docling fails; None if unreadable."""
    name = os.path.basename(path)
    if kind == "pdf" and first_time and not _no_docling:
        try:
            return docling_text(path)
        except ImportError:
            _no_docling.append(True)
            print("  Docling is not installed (pip install docling): new "
                  "PDFs are read the usual way")
        except Exception as e:
            print(f"  Docling could not read {name} ({type(e).__name__}): "
                  f"read the usual way")
    try:
        return get_text(path, kind)
    except Exception as e:
        print(f"  unreadable: {name} ({type(e).__name__}: {str(e)[:100]})")
        return None


def reread_with_docling(path, cache):
    """Read one PDF again with Docling; its old text goes to
    data/previous/text/."""
    if os.path.exists(cache):
        old = os.path.join(paths.PREVIOUS, "text",
                           os.path.relpath(cache, TEXT_DIR))
        os.makedirs(os.path.dirname(old), exist_ok=True)
        shutil.copy2(cache, old)
    with open(cache, "w", encoding="utf-8") as fh:
        fh.write(docling_text(path))
    print(f"  read by Docling: {os.path.basename(cache)}")


def load_manifest(path=MANIFEST):
    """The downloaded documents that exist on disk, each once (a manifest
    written on Windows carries backslashes)."""
    if not os.path.exists(path):
        sys.exit(f"missing {path} - run: python tenderlens.py prepare docs")
    docs, seen = [], set()
    with open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            lp = (r.get("local_path") or "").replace("\\", os.sep)
            lp = lp.replace("/", os.sep)
            if lp and lp not in seen and os.path.exists(lp):
                seen.add(lp)
                docs.append(dict(r, local_path=lp))
    print(f"{len(docs):,} downloaded documents in the manifest")
    if not docs:
        sys.exit("No document of the manifest is on disk: check its "
                 "local_path column.")
    return docs


def cache_path(text_dir, r):
    """Where one document's text is kept."""
    cat = r.get("unspsc4", "")
    name = f"{r.get('reference', '')}__{os.path.basename(r['local_path'])}.txt"
    return os.path.join(text_dir, cat, name[:180])


# ------------------------------------------------------------------- main
def main():
    """Extract the text of every document not extracted yet."""
    ap = argparse.ArgumentParser(description="extract the documents' text")
    ap.add_argument("--limit", type=int, default=0,
                    help="stop after N documents (quick test)")
    ap.add_argument("--refresh", action="store_true",
                    help="extract again the texts already extracted")
    ap.add_argument("--docling", nargs="+", metavar="REF", default=[],
                    help="read these tenders' PDFs again with Docling")
    args = ap.parse_args()

    done = reused = failed = skipped = 0
    for r in load_manifest():
        if args.limit and done + reused + failed >= args.limit:
            break
        kind = (r.get("sniffed") or "").lower()
        cache = cache_path(TEXT_DIR, r)
        if kind not in READERS:
            skipped += 1
        elif args.docling:
            if r.get("reference") in args.docling and kind == "pdf":
                reread_with_docling(r["local_path"], cache)
                done += 1
        elif os.path.exists(cache) and not args.refresh:
            reused += 1
        else:
            txt = read_document(r["local_path"], kind,
                                first_time=not os.path.exists(cache))
            if txt is None:
                failed += 1
                continue
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache, "w", encoding="utf-8") as fh:
                fh.write(txt)
            done += 1
            if done % 25 == 0:
                print(f"  {done:5d} extracted ...")
    print(f"text: {done} extracted, {reused} already done, {failed} "
          f"unreadable, {skipped} skipped (.doc, .zip, other) -> {TEXT_DIR}/")


if __name__ == "__main__":
    main()
