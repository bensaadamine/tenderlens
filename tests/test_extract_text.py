"""
Document text (prepare/extract_text.py) on files made here: a PDF with a
text page and a scanned page, an Excel file, a Word file. No data needed.

    python -m tests.test_extract_text
"""

import os
import sys
import tempfile
import zipfile

from prepare import extract_text as x

FAILS = 0


def check(name, ok):
    global FAILS
    print(("ok   " if ok else "FAIL ") + name)
    FAILS += 0 if ok else 1


def main():
    tmp = tempfile.mkdtemp()

    # Word: paragraphs and table cells
    path = os.path.join(tmp, "spec.docx")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml",
                   "<w:document><w:p><w:r><w:t>Engine: Honda GX390 or "
                   "equivalent</w:t></w:r></w:p><w:p><w:r><w:t>A &amp; B"
                   "</w:t></w:r></w:p></w:document>")
    check("Word: one line per paragraph, entities decoded",
          x.get_text(path, "docx").split("\n")[:2]
          == ["Engine: Honda GX390 or equivalent", "A & B"])

    try:
        from docling_core.types.doc import (BoundingBox, CoordOrigin,
                                            DocItemLabel, DoclingDocument,
                                            ProvenanceItem, Size)
    except ImportError:
        print("skipped (not installed: docling): the Docling reader")
    else:
        doc = DoclingDocument(name="t")
        doc.add_page(page_no=1, size=Size(width=600, height=800))

        def at(top):
            return ProvenanceItem(page_no=1, charspan=(0, 1), bbox=BoundingBox(
                l=50, t=800 - top, r=550, b=788 - top,
                coord_origin=CoordOrigin.BOTTOMLEFT))
        doc.add_heading("1. Background", prov=at(150))
        doc.add_text(DocItemLabel.TEXT, "It must include a Gamry Interface "
                     "5000E. " * 30, prov=at(200))
        doc.add_heading("ANNEX A - STATEMENT OF REQUIREMENT", prov=at(80))
        x._DOCLING[:] = [type("C", (), {"convert": lambda self, p: type(
            "R", (), {"document": doc})()})()]
        lines = x.docling_text("x.pdf").split("\n")
        x._DOCLING[:] = []
        check("Docling: each page top to bottom, headings marked, long "
              "paragraphs cut",
              lines[1] == "# ANNEX A - STATEMENT OF REQUIREMENT"
              and lines[3] == "# 1. Background"
              and lines[5] == "It must include a Gamry Interface 5000E."
              and lines[-1] == "\f")

    try:
        import openpyxl
        import pymupdf
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError as e:
        print(f"skipped (not installed: {e.name}): Excel, PDF and OCR checks")
        return 1 if FAILS else 0

    # Excel: every filled cell, one line per row, per sheet
    path = os.path.join(tmp, "items.xlsx")
    wb = openpyxl.Workbook()
    wb.active.title = "Annex A"
    wb.active.append(["Item", "Part number", "Qty"])
    wb.active.append(["Pump", "FLYGT 3085", 2])
    wb.save(path)
    text = x.get_text(path, "xlsx")
    check("Excel: sheet named, one line per row, numbers kept",
          text == "[sheet: Annex A]\nItem | Part number | Qty\n"
                  "Pump | FLYGT 3085 | 2")

    # PDF: page 1 has text; page 2 is an image of text (a scan)
    words = pymupdf.open()
    words.new_page().insert_text((72, 120), "STATEMENT OF REQUIREMENT",
                                 fontsize=28)
    picture = words[0].get_pixmap(dpi=150).tobytes("png")
    path = os.path.join(tmp, "rfp.pdf")
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Request for proposal: one pump, "
                               "delivered to Halifax.")
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842),
                                stream=picture)
    doc.new_page()                                   # a blank page
    doc.save(path)
    text = x.get_text(path, "pdf")
    pages = text.split("\x0c")
    check("PDF: a text page is read as text", "one pump" in pages[0])
    check("PDF: a scanned page is read by OCR, and says so",
          pages[1].startswith(x.OCR_MARK)
          and "REQUIREMENT" in pages[1].upper())
    check("PDF: a blank page is left alone", not pages[2].strip()
          and x.page_count(text) == 3)
    check("read again with --upgrade: only what was read the old way",
          x.needs_upgrade("pdf", "text page\x0c\x0c")
          and not x.needs_upgrade("pdf", text)
          and x.needs_upgrade("xlsx", "Item\nPump")
          and not x.needs_upgrade("xlsx", "[sheet: A]\nItem")
          and not x.needs_upgrade("pdf", x.DOCLING_MARK + "\n\x0c\x0c"))

    print(f"\n{FAILS} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
