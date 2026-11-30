"""
BRANDS - the rules of level 1 for ONE tender: the brand-like names in the
requirements (CFTA art. 509), and those the text itself clears because it
accepts an equivalent. The names left open are lettered by the local model,
then the M2 agent (agents/m2_spec_auditor.py).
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

# A measurement ("350W", "610MM") is never a model code.
# Units of measure: "5 kg", "230 V" - a number with a unit is a size,
# never a model code.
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

# "or equivalent", "or equal", "or better" (and French).
RE_OR_EQUIV = re.compile(
    r"or\s+(?:an?\s+)?(?:approved\s+)?equivalent"
    r"|or\s+(?:an?\s+)?equal\b|or\s+better\b|or\s+comparable\b"
    r"|ou\s+(?:l['’])?équivalent|ou\s+(?:un\s+)?équivalent"
    r"|\bequivalent\s+(?:product|model|item)s?\b", re.I)

# "equivalent to" written before the brand.
RE_EQUIV_TO = re.compile(r"equivalent\s+to\b|équivalent\s+à\b", re.I)

# Equivalents accepted in other words: clears every brand of the tender.
RE_EQUIV_ACCEPTED = re.compile(
    r"(?<!\bno\s)(?<!\bnot\s)\bequivalents?\b[^.?\n]{0,80}"
    r"\b(?:will|shall|may)\s+be\s+(?:accepted|considered)"
    r"|\b(?:products?|items?|equipment)\s+(?:that|which)\s+meets?\s+the\s+same"
    r"\s+(?:technical|specifications?)"
    r"|\béquivalents?\b[^.?\n]{0,80}\bseront\s+(?:acceptée?s|considérée?s)",
    re.I)


# The defence definition of "equivalent": NOT a clearance.
RE_DEFENCE_DEFINITION = re.compile(r"substitutes\s+and\s+alternatives", re.I)


def accepts_equivalents(text):
    """Does the buyer accept equivalents in other words than "or
    equivalent"? Bidders' questions are skipped."""
    lines = text.splitlines()
    return any(RE_EQUIV_ACCEPTED.search(line)
               and not RE_DEFENCE_DEFINITION.search(line)
               for line, asked in zip(lines, question_mask(lines))
               if not asked)

# A clause covering every brand name ("brand names are for reference only").
RE_DOC_CLAUSE = re.compile(
    r"(?:any|all|each|wherever|where|whenever)\b[^.\n]{0,80}"
    r"\b(?:brand|trade)\s*names?\b[^.\n]{0,120}\bequivalent\b"
    r"|\bbrand\s*names?\b[^.\n]{0,60}\bfor\s+reference\s+only\b"
    r"|\bno\s+intention\s+to\s+restrict\b[^.\n]{0,80}\bequivalent\b"
    r"|\breference\s+to\s+a\s+(?:brand|trade)\s*name\b[^.\n]{0,120}"
    r"\bequivalent\b", re.I)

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
    # more, found in tables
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
    # the product words themselves
    "make", "makes", "manufacturer", "manufacturers", "manufactured",
    "model", "models", "brand", "brands", "trade", "trademark", "part",
    "parts", "supplier", "suppliers", "vendor", "vendors", "oem",
    "product", "products", "equivalent", "unit", "units", "equipment",
    "system", "systems", "assembly", "kit", "set", "series",
    # standard-clause vocabulary
    "incoterms", "incoterm", "applicable", "trading", "partner", "partners",
    "pursuant", "withholding", "termination", "compliance", "applicant",
    "ownership", "accounts", "basis", "right", "rights", "parties", "code",
    "colonel", "sacc", "trafficking", "source", "act", "authority",
    "material", "customs", "tariff", "income", "insurance", "liability",
    "indemnity", "arbitration", "nscm", "cage", "ncage", "daat", "rdims",
    # table and form words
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


def _candidates(text):
    """Brand candidates in one document: each name with where it is."""
    found = {}
    lines = text.splitlines()
    in_q = question_mask(lines)
    run = 0
    for i, line in enumerate(lines):
        start, run = run, run + len(line) + 1
        # skip bidders' questions, very long lines, tables of contents
        if in_q[i]:
            continue
        if len(line) > 400:
            continue
        if "....." in line:
            continue
        # keep only lines with a trademark, product word, model code or maker sentence
        tm = bool(RE_TRADEMARK.search(line))
        ctx = bool(RE_MAKE_CONTEXT.search(line))
        model = bool(RE_MODEL_NEAR.search(line))
        if not (tm or ctx or model or RE_MAKER_LINE.search(line)):
            continue
        # each capitalised name on the line
        for m in RE_CAND.finditer(line):
            term = m.group(1).strip(" .-&")
            term = RE_NAME_TAIL.sub("", term).strip(" .-&") or term
            end = m.end()
            # "Genie GS-1930": the hyphenated last word is the model, not the maker
            if (" " in term and m.group(1).endswith("-")
                    and re.match(r"\d", line[end:end + 1])
                    and _plausible(term.rsplit(" ", 1)[0])):
                term = term.rsplit(" ", 1)[0]
                end = m.start(1) + len(term)
            if not _plausible(term):
                continue
            # needs: a model code right after (not a year or size), ™, or a maker
            tail = line[end:end + 25]
            mm = RE_MODEL_NEXT.match(tail)
            if mm and RE_YEAR.fullmatch(mm.group(0).strip(" -")):
                mm = None
            if mm and is_measure(mm.group(0).strip(" -")):
                mm = None
            maker = bool(RE_MAKER_BEFORE.search(line[:m.start()]))
            if not (RE_TRADEMARK.search(tail[:3]) or mm or maker):
                continue
            # a maker sentence may name three words: "Applied Test Systems"
            more = re.match(r"\s+([A-Z][A-Za-z&\-]{2,})\b", line[end:])
            if maker and not mm and more:
                term, end = f"{term} {more.group(1)}", end + more.end()
            # at a line start or after a colon: only with strong support (table cells)
            after_colon = bool(RE_SENTENCE_START.search(line[:m.start()]))
            at_start = bool(re.fullmatch(r"\s*(?:\d+[.)]\s*|[-*•]\s*)?",
                                         line[:m.start()]))
            if after_colon or at_start:
                if line[:m.start()].rstrip().endswith((".", "!", "?", ";")):
                    continue
                if not _strong_support(tail, line[end:]):
                    continue
            # a field label ("Colour:") or part of a standard's name: skip
            if tail[:1] in (":", "/", "="):
                continue
            if RE_STD_PREFIX.search(line[:m.start()]):
                continue
            # keep it, with page, line and position
            key = term.lower()
            found.setdefault(key, {"name": term, "occurrences": []})
            found[key]["occurrences"].append({
                "page": text.count("\f", 0, start) + 1,
                "line_no": i + 1,
                "pos": start + m.start(),
                "end": start + end,
                "line": _norm(line)[:300],
                "trademark": tm, "make_context": ctx,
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


def _brand_pattern(brand):
    """The brand as a whole word (a hyphen after it still counts)."""
    return re.compile(r"(?<![\w-])" + re.escape(brand) + r"(?!\w)", re.I)


# "or equivalent" ending a line: the PDF may print it above the brand.
RE_EQUIV_TAIL = re.compile(
    r"(?:or\s+(?:an?\s+)?(?:approved\s+)?(?:equivalent|equal)|"
    r"ou\s+(?:l['’]\s*)?(?:un\s+)?équivalent)\s*[.;]?\s*$", re.I)


def _tail_moved_up(text, m, lines_up=4):
    """Did the PDF print this sentence's "or equivalent" a few lines
    above the brand?"""
    ls = text.rfind("\n", 0, m.start()) + 1
    le = text.find("\n", m.end())
    rest = text[m.end():le if le >= 0 else len(text)]
    if re.search(r"[.;!?]\s*$", rest):
        return False                       # the brand's sentence ends here
    above = text[max(0, ls - 600):ls].split("\n")
    seen = 0
    for line in reversed(above):
        t = line.strip()
        if not t or re.fullmatch(r"[\d.()a-z]{1,8}", t):
            continue                       # blank or a clause number
        seen += 1
        if t[:1].islower() and RE_EQUIV_TAIL.search(t):
            return True
        if seen >= lines_up:
            break
    return False


def _qualified_anywhere(docs, brand, window, window_before):
    """Does the tender accept an equivalent for this brand anywhere?
    Read on the raw text, not only the candidates."""
    pat = _brand_pattern(brand)
    for d in docs:
        text = d["text"]
        for m in pat.finditer(text):
            after = text[m.end():m.end() + window]
            before = text[max(0, m.start() - window_before):m.start()]
            if RE_OR_EQUIV.search(after) or RE_EQUIV_TO.search(before):
                return f"{d['document']} offset {m.start()}"
            if _tail_moved_up(text, m):
                return f"{d['document']} offset {m.start()} (sentence end " \
                       f"printed above the brand)"
    return None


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


# Who cleared a name, in words for the case page.
CLEARED_BY = {
    "OK": "rule: an equivalent is accepted",
    "OK_BLANKET_CLAUSE": "rule: a clause accepts equivalents for the whole "
                         "document",
    "OK_EQUIV_PRODUCTS_CLAUSE": "rule: the Equivalent Products clause",
}

# Characters read after and before a mention for "or equivalent".
WINDOW, WINDOW_BEFORE = 200, 80


def _text_clearance(docs, name, blanket, equiv_clause):
    """The first reason the text clears this name, else None: "or
    equivalent" near it, then a clause for the whole tender."""
    qualified = _qualified_anywhere(docs, name, WINDOW, WINDOW_BEFORE)
    if qualified:
        return {"status": "OK", "qualified_at": qualified}
    if blanket:
        return {"status": "OK_BLANKET_CLAUSE"}
    if equiv_clause:
        return {"status": "OK_EQUIV_PRODUCTS_CLAUSE"}
    return None


def brands_without_equivalent(reference):
    """Level 1 for ONE tender -> ok (cleared by the text) and unresolved
    (for the local model), each name at its best line with an id."""
    docs = tender_documents(reference)
    if not docs:
        return {"reference": reference, "error": "no extracted text found",
                "documents": 0, "findings": [], "ok": [], "unresolved": [],
                "dropped": []}
    blanket = False
    equiv_clause = False
    per_brand = {}
    for d in docs:
        text = d["text"]
        clause = bool(RE_DOC_CLAUSE.search(text)) or accepts_equivalents(text)
        blanket = blanket or clause
        equiv_clause = equiv_clause or bool(RE_EQUIV_CLAUSE.search(text))
        view = amendment_view(text) if is_amendment(d) else \
            requirement_view(text)
        for c in _candidates(view):
            b = per_brand.setdefault(c["name"].lower(),
                                     {"name": c["name"], "hits": []})
            b["hits"] += [dict(occ, document=d["document"],
                               category=d["category"], blanket_clause=clause)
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
            "blanket_clause": best["blanket_clause"],
        }
        clear = _text_clearance(docs, b["name"], blanket, equiv_clause)
        if clear:
            row.update(clear, decided_by=CLEARED_BY[clear["status"]])
            ok.append(row)
        else:
            unresolved.append(dict(row, decided_by="the rules leave it open"))
    return {"reference": reference, "documents": len(docs),
            "blanket_clause": blanket, "equiv_products_clause": equiv_clause,
            "findings": [], "ok": ok, "unresolved": unresolved, "dropped": []}
