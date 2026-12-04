"""
DOCUMENTS - one tender's text, and where things sit in it. Every tool that
reads a tender goes through here:

    tender_documents(ref)            the tender's extracted documents
                                     (data/text/<category>/<ref>__*.txt)
    scope_mask / requirement_view    which lines are the requirements section,
                                     read from the headings like a switch
    table_range                      the table a line is in (Docling's marks)
    question_mask(lines)             which lines are a bidder speaking (Q&A)
    is_amendment / amendment_view    an amendment, reduced to what the buyer
                                     changes or answers
    quote_in_documents(docs, ...)    are these words really in the document?
                                     Every quote an agent gives is checked here.
"""

import os
import re

from tools import paths

# Where the extracted texts are.
TEXT_DIR = paths.TEXT

def alpha_count(s):
    """How many letters a string holds."""
    return sum(c.isalpha() for c in s)


# Headings that open the requirements section (incl. "<word> REQUIREMENTS")
RE_SPEC_HEAD = re.compile(r"""
    \bstatement\ of\ (?:requirements?|work)\b
  | \bpurchase\ description\b
  | \btechnical\ (?:specifications?|requirements?|description)\b
  | \bmandatory\ (?:technical\ )?(?:requirements?|criteria)\b
  | \bdescription\ of\ (?:the\ )?(?:requirements?|work|goods)\b
  | \bscope\ of\ (?:work|the\ requirement)\b
  | \bspecifications?\b
  | \b(?:technical\ )?evaluation\ matrix\b
  | \bdata\ table\b
  | \b(?:énoncé\ des\ travaux|besoin\ technique|devis)\b
  | ^(?:[a-zà-ÿ]+\ ){0,2}requirements?$
""", re.I | re.X)

# Administrative headings: they close it (tested first)
RE_ADMIN_HEAD = re.compile(r"""
    \bsecurity\ requirements?\b | \binsurance\b
  | \bbasis\ of\ (?:payment|selection)\b
  | \bcertifications?\b | \bresulting\ contract\ clauses\b
  | \bbidder\ instructions\b | \bbid\ preparation\b
  | \bgeneral\ information\b | \bevaluation\ procedures\b
  | \btable\ of\ contents\b | \blist\ of\ annexes\b
  | \bterms\ of\ payment\b | \binvoicing\b | \bdeclaration\b
  | \breciprocal\ procurement\b | \bapplicable\ documents\b
  | \bgeneral\ conditions\b | \bstandard\ instructions\b
  | \bintegrity\ provisions\b | \bsubmission\ of\ bids\b
""", re.I | re.X)

# PART / ANNEX / SECTION n: closes it, unless the heading names the
# requirements
RE_STRUCT_HEAD = re.compile(
    r"^(?:part|partie|annex|annexe|appendix|appendice|attachment|section)"
    r"\s*[-–—:]?\s*[A-Za-z0-9]{1,3}\b", re.I)

# Page headers repeated on every page, not headings
RE_RUNNING_HEAD = re.compile(r"^(?:A/)?(?:DLP|DAAT|RDIMS|TBIPS|SACC|CCC)\b", re.I)

# Table-of-contents lines (dot leaders, page number)
RE_TOC_ENTRY = re.compile(r"(?:\.{3,}|…)\s*\d{1,4}$|\s{2,}\d{1,4}$")

# A numbered clause title: "10.  Evaluation Procedures"
RE_NUM_HEAD = re.compile(r"^\d{1,2}(?:\.\d{1,2})*\.?\s{2,}[A-Z]")


def is_heading(line):
    """Could this line be a section heading? Only its shape counts: 5-90
    characters, mostly upper case or a numbered clause title.
    """
    s = line.strip()
    if not (5 <= len(s) <= 90):
        return False
    if RE_RUNNING_HEAD.match(s) or RE_TOC_ENTRY.search(s):
        return False
    letters = [ch for ch in s if ch.isalpha()]
    if len(letters) < 5:
        return False
    if sum(ch.isupper() for ch in letters) / len(letters) >= 0.85:
        return True
    return bool(RE_NUM_HEAD.match(s))


def heading_title(body, i):
    """The heading at line i, joined with the next line when the PDF split
    it ("ANNEX C" + "TECHNICAL EVALUATION MATRIX").
    """
    s = body[i].strip()
    if RE_STRUCT_HEAD.match(s) and alpha_count(RE_STRUCT_HEAD.sub("", s, 1)) < 3:
        for k in (i + 1, i + 2):
            if k < len(body) and is_heading(body[k]):
                return s + " - " + body[k].strip()
    return s


# The first line of a text read by Docling: there, a heading starts with #.
DOCLING_MARK = "[read by Docling - a heading starts with #]"


def _headings(body):
    """For each line, its heading title, or "" when it is not a heading:
    Docling marks its headings; otherwise the line's shape decides."""
    if body and body[0].startswith(DOCLING_MARK):
        return [l.lstrip("#").strip() if l.startswith("#") else ""
                for l in body]
    return [heading_title(body, i) if is_heading(l) else ""
            for i, l in enumerate(body)]


def scope_mask(body):
    """For each line: is it inside the part that describes what is bought?

    Reads the headings in order, like a switch: a requirements heading
    (STATEMENT OF REQUIREMENT, SPECIFICATIONS...) turns it on, an
    administrative heading (INSURANCE, BASIS OF PAYMENT...) or a new
    PART/ANNEX turns it off; other lines keep the current state.

    Returns (mask, mode). mode is "section" when a requirements heading was
    found; otherwise "whole" and every line is kept - reading everything is
    safer than cutting at random.
    """
    mask = [False] * len(body)
    inside = False
    found = False
    for i, s in enumerate(_headings(body)):
        if s:
            if RE_ADMIN_HEAD.search(s):
                inside = False
            elif RE_SPEC_HEAD.search(s):
                inside = True
                found = True
            elif RE_STRUCT_HEAD.match(s):
                inside = False
        mask[i] = inside
    if not found:
        return [True] * len(body), "whole"
    return mask, "section"


# A table read by Docling starts and ends with these lines.
TABLE_START, TABLE_END = "[table]", "[end of table]"


def table_range(lines, i):
    """(first, last + 1) of the table line i is in, from Docling's table
    marks; None outside a table or in a text without marks."""
    start = next((k for k in range(i, -1, -1)
                  if lines[k] in (TABLE_START, TABLE_END)), None)
    if start is None or lines[start] != TABLE_START:
        return None
    end = next((k for k in range(i, len(lines)) if lines[k] == TABLE_END),
               None)
    return None if end is None else (start, end + 1)


def tender_documents(reference, text_dir=None):
    """The tender's extracted documents: category, document name, text."""
    text_dir = text_dir or TEXT_DIR
    out = []
    if not os.path.isdir(text_dir):
        return out
    for cat in sorted(os.listdir(text_dir)):
        d = os.path.join(text_dir, cat)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".txt") or not fn.startswith(reference + "__"):
                continue
            with open(os.path.join(d, fn), encoding="utf-8",
                      errors="replace") as f:
                out.append({"category": cat,
                            "document": fn[len(reference) + 2:-4],
                            "text": f.read()})
    return out


# A question or answer number ("11", "#11", "No. 11").
_QA_NUM = r"\s*(?:#|no\.?|n[oº]\.?)?\s*\d+"

# After a one-letter marker ("Q1:", "A1."): a separator, so a decimal
# ("A 5.08 cm") or a list item ("a) Seating") is not a marker.
_QA_SEP = r"\s*(?:[:)\-]|\.(?!\d)|$)"

# A bidder's question starts ("Question 11"): a brand there is never the
# buyer's requirement.
RE_QUESTION = re.compile(
    rf"^\s*(?:#+\s*)?(?:question{_QA_NUM}\b|q{_QA_NUM}{_QA_SEP})", re.I)
# The buyer's answer starts, often unnumbered ("Answer:", "Response:").
RE_ANSWER = re.compile(
    rf"^\s*(?:#+\s*)?(?:(?i:answer|response|réponse|reply)\b"
    rf"|[AR]{_QA_NUM}{_QA_SEP}|[AR]\s*[:\-])")


# Lines read ahead for a question's answer (0: a question closes at its
# first blank line).
QA_LOOKAHEAD = 40

# An amendment by its file name.
RE_AMEND_NAME = re.compile(r"amend|amd|modif|addend|(?<![a-z])q&?a\d", re.I)

# An amendment by its cover page ("Amendment No. 002").
RE_AMEND_HEAD = re.compile(
    r"\b(?:amendment|amendement|modification|modificatif|addendum)\s*"
    r"(?:no\.?|n[o°º]\.?|#|number)?\s*\d", re.I)

# A change clause in an amendment ("delete", "replace", "now reads").
RE_CHANGE = re.compile(
    r"\b(?:delete[sd]?|replace[sd]?|insert(?:ed)?|add(?:ed)?\s+(?:the\s+"
    r"following|to)|is\s+(?:amended|added|revised)|amended\s+to\s+read|"
    r"now\s+reads?|shall\s+now|supprim\w*|remplac\w*|ajout\w*|insér\w*|"
    r"est\s+modifi\w*)\b", re.I)

# Lines kept after a change clause or an answer.
AMEND_BLOCK = 40


def requirement_mask(lines):
    """(one bool per line: inside the requirements section, "section"), or
    (all True, "whole") when no section is found."""
    mask, mode = scope_mask(lines)
    return (list(mask), mode) if mode == "section" else \
        ([True] * len(lines), "whole")


def requirement_view(text):
    """The document with everything outside its requirements section blanked
    - same length, so offsets and line numbers still point into the
    original."""
    lines = text.split("\n")
    mask, mode = requirement_mask(lines)
    if mode != "section":
        return text
    return "\n".join(l if k else " " * len(l) for l, k in zip(lines, mask))


def _norm_quote(s):
    """Lowercase letters and digits only, for comparing quotes."""
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def quote_in_documents(docs, file, line):
    """Are these words really in the named document? (else in any of the
    tender's documents, when the name is written another way). A line cut
    with '...' counts if every piece is there, in order."""
    parts = [_norm_quote(p)
             for p in re.split(r"\.\.\.+|\u2026", str(line or ""))]
    parts = [p for p in parts if p]
    if not parts or sum(len(p) for p in parts) < 4:
        return False
    named = [d for d in docs if d["document"] == file]
    for d in named or docs:
        text, at = d.setdefault("_norm", _norm_quote(d["text"])), 0
        for p in parts:
            at = text.find(p, at)
            if at < 0:
                break
            at += len(p)
        else:
            return True
    return False


def is_amendment(doc):
    """By file name, or by the cover page ("Amendment No. ... 002")."""
    if RE_AMEND_NAME.search(doc.get("document", "")):
        return True
    head = [l for l in doc["text"].splitlines()[:200] if l.strip()][:25]
    return bool(RE_AMEND_HEAD.search("\n".join(head)))


def amendment_view(text):
    """The amendment with everything but buyer changes, answers and restated
    requirement sections blanked - same length, so every character offset and
    line number still points into the original. A kept block is one
    paragraph: it ends at the first blank line after some text, at a
    bidder's question (kept visible, so the brand rules know a bidder
    speaks), or after AMEND_BLOCK lines. The "or equivalent" check still
    reads the whole amendment."""
    lines = text.split("\n")
    keep = [False] * len(lines)
    mask, mode = requirement_mask(lines)
    if mode == "section":
        keep = list(mask)
    left, has = 0, False
    for i, line in enumerate(lines):
        if RE_QUESTION.match(line):
            left = 0
            keep[i] = True
        elif RE_ANSWER.match(line) or RE_CHANGE.search(line):
            left, has = AMEND_BLOCK, False
            keep[i] = True
            left -= 1
            continue
        if left:
            if not line.strip():
                if has:
                    left = 0
                    continue
            else:
                has = True
            keep[i] = True
            left -= 1
    return "\n".join(l if k else " " * len(l) for l, k in zip(lines, keep))


def question_mask(lines):
    """For each line: is it inside a bidder's question (amendment Q&A)?
    Shared by the brand rules (_candidates) and the M2 agent, so both use one
    definition of "a bidder is speaking".
    A bidder's question is ONE PARAGRAPH: the block closes at an answer
    marker, or at the first blank line after the question's text.
    """
    mask = []
    in_question = has_text = False
    until = -1
    for i, line in enumerate(lines):
        mq = RE_QUESTION.match(line)
        if mq:
            in_question = True
            has_text = bool(line[mq.end():].strip(" :.)-#\t"))
            until = -1
            for j in range(i + 1, min(len(lines), i + 1 + QA_LOOKAHEAD)):
                if RE_QUESTION.match(lines[j]):
                    break
                if RE_ANSWER.match(lines[j]):
                    until = j
                    break
        elif in_question:
            if RE_ANSWER.match(line):
                in_question = False
            elif i < until:
                pass
            elif not line.strip():
                if has_text:
                    in_question = False
            else:
                has_text = True
        mask.append(in_question)
    return mask
