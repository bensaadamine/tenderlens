"""
BRANDS - the rules of level 1 for ONE tender: the brand-like names in the
requirements (CFTA art. 509), those Canada's Equivalent Products clause
clears, and the lines that speak of an equivalent. The local model says what
each of those lines covers, then letters the names left open; the M2 agent
checks its findings (agents/m2_spec_auditor.py).
"""


import re
import string

from tools.documents import (amendment_view, is_amendment, question_mask,
                       requirement_view, tender_documents)


# One or two capitalised words: a possible brand name.
RE_CAND = re.compile(
    r"\b([A-Z][A-Za-z&.\-]{2,}(?:\s+[A-Z][A-Za-z&.\-]{2,})?)\b")

# A model-like code somewhere on the line.
RE_MODEL_NEAR = re.compile(r"(?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9\-]{1,8}\b")

# A model code right after the name: "Leica TS16", "Palfinger model PK11001".
RE_MODEL_NEXT = re.compile(
    r"^[\s\-]{0,2}"
    r"(?:(?:model|modèle|series|série|p/?n|part\s+(?:no\.?|number))"
    r"\s*[:#]?\s*)?"
    r"(?=[A-Za-z0-9\-/.]*\d)[A-Z0-9][A-Za-z0-9\-/.]{1,14}\b", re.I)

# A year is never a model code.
RE_YEAR = re.compile(r"(?:19|20)\d\d")

# Units of measure: a number with a unit ("350W", "610MM", "5 kg") is a size, never a model code.
UNIT = (r"(?:km/h|kph|mph|m/s|m3|m³|cm3|cm³|mm3|ft3|ft³|"
        r"mm|cm|dm|km|m|nm|um|µm|in|inch|inches|ft|"
        r"kg|mg|g|lb|lbs|oz|"
        r"ml|mL|l|L|cc|"
        r"kV|mV|V|mA|A|kW|MW|W|VA|kVA|"
        r"GHz|MHz|kHz|Hz|rpm|"
        r"psi|kPa|MPa|bar|mbar|"
        r"°C|°F|degC|"
        r"%|dB|lm|lx|cd|"
        r"GB|TB|MB|Mbps|Gbps|dpi|ppi|px|"
        r"Nm|BTU|CFM|lpm|gpm)")
RE_MEASURE = re.compile(r"(\d[\d.,]*)\s?(" + UNIT + r")(?![A-Za-z0-9])", re.I)


# One-letter units (m, W, L...), case-sensitive.
ONE_LETTER_UNITS = {c for c in string.ascii_letters
                    if re.fullmatch("(?:" + UNIT + ")", c)}


def is_measure(token):
    """Is this token a number + unit (a measurement, not a model code)?"""
    m = RE_MEASURE.match(token)
    if not m:
        return False
    unit = m.group(2)
    if len(unit) > 1:
        return True
    return (unit in ONE_LETTER_UNITS
            and 3 <= sum(ch.isdigit() for ch in m.group(1)) <= 4)

# A sentence or a field starts just before the name.
RE_SENTENCE_START = re.compile(r"[.!?;:]\s+$")

# Trademark signs.
RE_TRADEMARK = re.compile(r"[®™]")

# A sentence naming the maker: "manufactured by", "approved distributor of", "genuine".
MAKER_INTRO = (r"(?:\b(?:manufactured|made|produced|fabriqu[ée]e?s?)\s+(?:by|par)"
               r"|\b(?:authori[sz]ed|approved|certified|official)\s+"
               r"(?:distributor|dealer|reseller|retailer|partner)s?\s+(?:of|for)"
               r"|\bgenuine)")
RE_MAKER_BEFORE = re.compile(MAKER_INTRO + r"\s+$", re.I)
RE_MAKER_LINE = re.compile(MAKER_INTRO, re.I)

# Words that introduce a product: make, brand, model, part number...
RE_MAKE_CONTEXT = re.compile(
    r"\b(?:manufacturer|manufactured by|make|makes|brand|brand name|"
    r"trade name|trademark|model|part number|p/?n|oem|supplier of|"
    r"produced by|marque|fabricant|modèle)\b", re.I)

# Words saying an equivalent may be offered: the local model reads these lines.
RE_EQUIV_WORDS = re.compile(
    r"equivalen|équivalen|\bor\s+(?:an?\s+)?equal\b|\bor\s+better\b"
    r"|\bor\s+comparable\b|\bfor\s+reference\s+only\b", re.I)


def equivalence_lines(lines, asked):
    """The lines that speak of an equivalent, bidders' questions skipped."""
    return [i for i, line in enumerate(lines)
            if not asked[i] and RE_EQUIV_WORDS.search(line)]

# Generic words after a name (model, series, part no.) are not part of it.
RE_NAME_TAIL = re.compile(
    r"(?:\s+(?:models?|series|type|part|p/?n|no\.?|modèle|série))+$", re.I)

# Canada's standard Equivalent Products clause (B3000T): clears every brand.
RE_EQUIV_CLAUSE = re.compile(
    r"\bequivalent\s+in\s+form\s*,?\s*fit\s*,?\s*(?:and\s+)?function"
    r"|\béquivalents?\b[^.\n]{0,60}\bforme\b[^.\n]{0,60}\bfonction"
    r"|\b(?:substituts?|produits?)\b[^.\n]{0,60}\béquivalents?\b[^.\n]{0,100}"
    r"\bpris\s+en\s+considération"
    r"|\bB3000T\b", re.I)

# Standards bodies: citing a standard is not a lock-in.
STANDARDS = {
    "csa", "ulc", "ansi", "astm", "nfpa", "iec", "din", "nema", "sae", "mil",
    "ieee", "nist", "cgsb", "iso", "en", "ul", "api", "awwa", "aashto", "cga",
    "tssa", "bifma", "ansi/bifma", "cmvss", "fmvss", "epa", "nsf", "fcc",
    "ppp", "unece", "ece", "cfps", "aap", "stanag", "dnd", "nato",
}

# Contract, place, date and form words: never a brand.
STRUCTURAL = {
    "annex", "annexe", "appendix", "appendice", "article", "attachment",
    "section", "clause", "paragraph", "page", "part", "phase", "item",
    "table", "figure", "note", "notes", "schedule", "amendment", "revision",
    "number", "reference", "solicitation", "tender", "contract", "request",
    "proposal", "quotation", "bidder", "bidders", "offeror", "offerors",
    "contractor", "canada", "canadian", "ottawa", "quebec", "ontario",
    "alberta", "manitoba", "saskatchewan", "nunavut", "yukon", "halifax",
    "toronto", "montreal", "vancouver", "winnipeg", "edmonton", "calgary",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday",
    "class", "type", "group", "level", "option", "line", "column", "row",
    "total", "version", "form", "chapter", "exhibit", "addendum",
    "department", "national", "defence", "defense", "public", "services",
    "procurement", "government", "minister", "ministry", "agency", "crown",
    "work", "works", "goods", "service", "delivery", "warranty", "payment",
    "price", "cost", "quantity", "description", "specification", "general",
    "mandatory", "technical", "evaluation", "criteria", "requirement",
    "requirements", "bid", "bids", "award", "closing", "date", "time",
    "the", "and", "all", "any", "for", "with", "this", "that", "shall",
    "must", "will", "may", "each", "such", "other", "new", "used",
    "english", "french", "yes", "no", "n/a", "tbd", "samples", "sample",
    "make", "makes", "manufacturer", "manufacturers", "manufactured",
    "model", "models", "brand", "brands", "trade", "trademark", "part",
    "parts", "supplier", "suppliers", "vendor", "vendors", "oem",
    "product", "products", "equivalent", "unit", "units", "equipment",
    "system", "systems", "assembly", "kit", "set", "series",
    "incoterms", "incoterm", "applicable", "trading", "partner", "partners",
    "pursuant", "withholding", "termination", "compliance", "applicant",
    "ownership", "accounts", "basis", "right", "rights", "parties", "code",
    "colonel", "sacc", "trafficking", "source", "act", "authority",
    "material", "customs", "tariff", "income", "insurance", "liability",
    "indemnity", "arbitration", "nscm", "cage", "ncage", "daat", "rdims",
    "bldg", "building", "amendement", "modification", "tables", "see",
    "figure", "valid", "process", "testing", "fees", "draft", "index",
    "package", "method", "notes", "contact", "officer", "courriel", "email",
    "tel", "fax", "irem", "red", "white", "blue", "black", "yellow", "green",
    "newfoundland", "labrador", "brunswick", "nova", "scotia", "british",
    "columbia", "prince", "edward", "northwest", "territories",
    "minimum", "maximum", "approximately", "approx", "width", "height",
    "depth", "length", "weight", "displacement", "capacity", "subsection",
    "rule", "labels", "label", "paint", "name", "electric", "diesel",
    "gasoline", "hangar", "upcoming", "truck", "trucks", "vehicle",
    "vehicles", "power", "speed",
    "question", "questions", "answer", "answers", "response", "responses",
    "réponse", "reply", "clarification",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct",
    "nov", "dec", "janv", "févr", "avr", "juil", "déc", "refer", "per",
}


def _norm(s):
    """Collapse whitespace."""
    return re.sub(r"\s+", " ", s).strip()


def _plausible(term):
    """Can this word be a brand? Not a contract word, not a standard,
    starts with a capital, right length."""
    low = term.lower()
    head = low.split()[0]
    if low in STRUCTURAL or low in STANDARDS:
        return False
    if head in STRUCTURAL or head in STANDARDS:
        return False
    if re.split(r"[-/]", head)[0] in STANDARDS:
        return False
    if len(term) < 3 or len(term) > 40:
        return False
    if not re.match(r"^[A-Z]", term):
        return False
    if term.isupper() and len(term) <= 3:
        return False
    return True

# A standards body and a slash before the name: "ANSI/SAIA A92.2".
RE_STD_PREFIX = re.compile(r"\b[A-Z]{2,6}\s*/\s*$")


# A strong model code: letters AND digits ("GX390").
RE_STRONG_MODEL = re.compile(
    r"^[\s\-]{0,2}(?:(?:model|modèle|series|série)\s*[:#]?\s*)?"
    r"(?=[A-Za-z0-9\-/.]*[A-Za-z])(?=[A-Za-z0-9\-/.]*\d)"
    r"[A-Z0-9][A-Za-z0-9\-/.]{1,14}\b", re.I)


def _strong_support(tail, rest):
    """A name opening a line needs strong support: a real model code
    (letters and digits) or a short table cell."""
    if RE_TRADEMARK.search(tail[:3]) or RE_STRONG_MODEL.match(tail):
        return True
    return len(rest.split()) <= 3


def _may_name_brand(line):
    """Can this line name a brand? Not too long, not a table of contents,
    and it holds a trademark, a product word, a model code or a maker
    sentence."""
    return (len(line) <= 400 and "....." not in line
            and bool(RE_TRADEMARK.search(line) or RE_MAKE_CONTEXT.search(line)
                     or RE_MODEL_NEAR.search(line)
                     or RE_MAKER_LINE.search(line)))


def _supported_name(line, m):
    """The name a capitalised match stands for and where it ends, when a
    model code (not a year or a size), a trademark or a maker sentence backs
    it; else None."""
    term = m.group(1).strip(" .-&")
    term = RE_NAME_TAIL.sub("", term).strip(" .-&") or term
    end = m.end()
    if (" " in term and m.group(1).endswith("-")
            and re.match(r"\d", line[end:end + 1])
            and _plausible(term.rsplit(" ", 1)[0])):
        term = term.rsplit(" ", 1)[0]
        end = m.start(1) + len(term)
    if not _plausible(term):
        return None
    before, tail = line[:m.start()], line[end:end + 25]
    mm = RE_MODEL_NEXT.match(tail)
    if mm and (RE_YEAR.fullmatch(mm.group(0).strip(" -"))
               or is_measure(mm.group(0).strip(" -"))):
        mm = None
    maker = bool(RE_MAKER_BEFORE.search(before))
    if not (RE_TRADEMARK.search(tail[:3]) or mm or maker):
        return None
    more = re.match(r"\s+([A-Z][A-Za-z&\-]{2,})\b", line[end:])
    if maker and not mm and more:
        term, end = f"{term} {more.group(1)}", end + more.end()
    if (RE_SENTENCE_START.search(before)
            or re.fullmatch(r"\s*(?:\d+[.)]\s*|[-*•]\s*)?", before)):
        if before.rstrip().endswith((".", "!", "?", ";")):
            return None
        if not _strong_support(tail, line[end:]):
            return None
    if tail[:1] in (":", "/", "=") or RE_STD_PREFIX.search(before):
        return None
    return term, end


def _candidates(text):
    """Brand candidates in one document, bidders' questions skipped: each
    name with where it is."""
    found = {}
    lines = text.splitlines()
    in_q = question_mask(lines)
    run = 0
    for i, line in enumerate(lines):
        start, run = run, run + len(line) + 1
        if in_q[i] or not _may_name_brand(line):
            continue
        for m in RE_CAND.finditer(line):
            got = _supported_name(line, m)
            if not got:
                continue
            term, end = got
            found.setdefault(term.lower(), {"name": term, "occurrences": []})
            found[term.lower()]["occurrences"].append({
                "page": text.count("\f", 0, start) + 1,
                "line_no": i + 1,
                "pos": start + m.start(),
                "end": start + end,
                "line": _norm(line)[:300],
                "trademark": bool(RE_TRADEMARK.search(line)),
                "make_context": bool(RE_MAKE_CONTEXT.search(line)),
            })
    return list(found.values())


# A requirement line (must, shall, minimum...): better evidence.
RE_REQ_LINE = re.compile(
    r"\b(?:must|shall|required?|minimum|maximum|min\.?|max\.?|"
    r"not\s+exceed|at\s+least)\b|≥|≤|>=|<=", re.I)

# A line that only mentions the brand (manual, packing list, file name): weak evidence.
RE_WEAK_LINE = re.compile(
    r"\b(?:quick\s+guide|user\s+manual|guide|manual|datasheet|data\s+sheet|"
    r"brochure|catalogue|catalog|quantity|qty|packing|annex|appendix|"
    r"table\s+of\s+contents|\.pdf|\.docx?|\.xlsx?)\b", re.I)


def _evidence_rank(occ):
    """Scores a line: is the brand specified here or only mentioned?
    Used to pick the best quote."""
    line = occ["line"]
    score = 0
    if occ["trademark"]:
        score += 4
    if occ["make_context"]:
        score += 3
    if RE_REQ_LINE.search(line):
        score += 3
    if RE_WEAK_LINE.search(line):
        score -= 4
    if len(line) < 25:
        score -= 1
    return score


def brands_without_equivalent(reference):
    """Level 1 for ONE tender -> ok (cleared by the Equivalent Products
    clause) and unresolved (for the local model), each name at its best line
    with an id and every line it is on."""
    docs = tender_documents(reference)
    if not docs:
        return {"reference": reference, "error": "no extracted text found",
                "documents": 0, "findings": [], "ok": [], "unresolved": [],
                "dropped": []}
    equiv_clause = any(RE_EQUIV_CLAUSE.search(d["text"]) for d in docs)
    per_brand = {}
    for d in docs:
        text = d["text"]
        view = amendment_view(text) if is_amendment(d) else \
            requirement_view(text)
        for c in _candidates(view):
            b = per_brand.setdefault(c["name"].lower(),
                                     {"name": c["name"], "hits": []})
            b["hits"] += [dict(occ, document=d["document"],
                               category=d["category"])
                          for occ in c["occurrences"]]
    ok, unresolved = [], []
    for n, b in enumerate(per_brand.values(), 1):
        hits = b["hits"]
        best = max(hits, key=_evidence_rank)
        row = {
            "id": n, "brand": b["name"],
            "document": best["document"], "category": best["category"],
            "page": best["page"], "line_no": best["line_no"],
            "evidence": best["line"],
            "occurrences": len(hits),
            "documents": sorted({h["document"] for h in hits}),
            "locations": [f"{h['document']} p.{h['page']} l.{h['line_no']}"
                          for h in sorted(hits, key=lambda h: (h["document"],
                                                               h["page"]))],
            "at": sorted({(h["document"], h["line_no"]) for h in hits}),
        }
        if equiv_clause:
            ok.append(dict(row, status="OK_EQUIV_PRODUCTS_CLAUSE",
                           decided_by="rule: the Equivalent Products clause"))
        else:
            unresolved.append(dict(row, decided_by="the rules leave it open"))
    return {"reference": reference, "documents": len(docs),
            "equiv_products_clause": equiv_clause,
            "findings": [], "ok": ok, "unresolved": unresolved, "dropped": []}
