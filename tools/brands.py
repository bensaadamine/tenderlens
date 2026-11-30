"""
BRANDS - level 1 for ONE tender: brand names the specification requires
without accepting an equivalent (CFTA art. 509).

Three steps: find candidates (regex), check them on Wikidata, clear the ones
the text allows. Result: findings, ok, unresolved (for the agent), dropped.

    python -m tools.brands --tender <ref> [--offline]
"""


import sys
import argparse
import json
import re
import string

from tools.documents import (amendment_view, is_amendment, question_mask,
                       requirement_view, tender_documents)
from tools.wikidata import load_cache, verify_brand

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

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

# Lists of makes ("Chevrolet ... / Ford ... / Dodge ..."): a choice, not a lock-in.
MAKE_LIST_MIN = 3       # distinct makes on list-shaped lines
MAKE_LIST_WINDOW = 6    # lines either side
# A standards body and a slash before the name: "ANSI/SAIA A92.2".
RE_STD_PREFIX = re.compile(r"\b[A-Z]{2,6}\s*/\s*$")
# A short list line opening with a name.
RE_LIST_LINE = re.compile(
    r"^\s*(?:\d+[.)]\s*|[-*•]\s*)?([A-Z][A-Za-z\-]{2,})\s+\S")
# A number with a unit: a measurement line, not a list of makes.
RE_UNIT_AFTER_NUM = re.compile(
    r"\d\s*(?:kg|lbs?|mm|cm|in\b|m\b|l\b|km|kw|hp|v\b|a\b|%|°)", re.I)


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


# Approved-products lists: items marked (a), 1., bullets...
RE_ENUM_LINE = re.compile(
    r"^\s*(?:\(?[a-z]\)|\(?[ivx]{1,4}\)|\(?\d{1,2}[.)]|[-*\u2022])\s+(\S.*)$")
# The list's introduction: approved, acceptable, one of the following.
RE_APPROVED_INTRO = re.compile(
    r"\b(?:approved|acceptable|accepted|qualified|any(?: one)? of the "
    r"following|one of the following)\b", re.I)
# An item's first word: its make.
RE_MAKE_WORD = re.compile(r"[A-Za-z][A-Za-z\-]+")
# An item names a product: a model code or ™/®.
RE_ITEM_PRODUCT = re.compile(
    r"\b(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z\d]{2,}\b|\b\d{3,}\b|[\u00ae\u2122]")
APPROVED_LIST_MIN = 2   # distinct makes
INTRO_LINES = 3         # non-blank lines above the first item


def _in_approved_list(lines, line_no):
    """Is this line in a list of approved products naming 2+ makes?"""
    i = line_no - 1
    if not (0 <= i < len(lines)) or not RE_ENUM_LINE.match(lines[i]):
        return False
    first = last = i                       # the list: items and blank lines
    while first > 0 and (RE_ENUM_LINE.match(lines[first - 1])
                         or not lines[first - 1].strip()):
        first -= 1
    while last + 1 < len(lines) and (RE_ENUM_LINE.match(lines[last + 1])
                                     or not lines[last + 1].strip()):
        last += 1
    makes = set()
    for line in lines[first:last + 1]:
        m = RE_ENUM_LINE.match(line)
        if not m or not RE_ITEM_PRODUCT.search(m.group(1)):
            continue
        w = RE_MAKE_WORD.search(m.group(1))
        if w:
            makes.add(w.group(0).lower())
    intro = [l for l in lines[max(0, first - 12):first] if l.strip()]
    return (len(makes) >= APPROVED_LIST_MIN
            and bool(RE_APPROVED_INTRO.search(" ".join(intro[-INTRO_LINES:]))))


def _in_make_list(lines, line_no):
    """Is this line in a list of 3+ makes ("Chevrolet / Ford / Dodge")?"""
    i = line_no - 1
    lo, hi = max(0, i - MAKE_LIST_WINDOW), min(len(lines), i + MAKE_LIST_WINDOW + 1)
    makes = set()
    for line in lines[lo:hi]:
        m = RE_LIST_LINE.match(line)
        if not m or "/" not in line or len(line.split()) > 8:
            continue
        if RE_UNIT_AFTER_NUM.search(line):
            continue
        makes.add(m.group(1).lower())
    mine = RE_LIST_LINE.match(lines[i]) if i < len(lines) else None
    return bool(mine) and len(makes) >= MAKE_LIST_MIN


# Operating systems and browsers: the buyer's computer, not a lock-in.
PLATFORM_NAMES = ("windows", "microsoft windows", "macos", "mac os", "os x",
                  "linux", "ubuntu", "red hat", "rhel", "unix", "ios",
                  "android", "chrome os", "chromeos", "internet explorer",
                  "microsoft edge")


def is_platform(name):
    """Is this name an operating system or a browser?"""
    n = _norm(name).lower()
    return any(n == p or n.startswith(p + " ") for p in PLATFORM_NAMES)


# Small words skipped when matching an acronym to its words.
_SMALL = ("for", "of", "and", "the", "de", "du", "des", "et", "la", "le")
# An acronym the tender spells out: "Request for Supply Arrangement (RFSA)".
RE_DEFINED = re.compile(
    r"((?:[A-Z][\w'\u2019-]*\s+(?:(?:for|of|and|the|de|du|des|et|la|le)\s+)?){2,8})"
    r"\(([A-Z][A-Z0-9]{1,7})\)")
# A web address: a name inside it is never a brand.
RE_URL = re.compile(
    r"(?:https?://|www\.)\S+|\b\S+\.(?:gc\.ca|ca|com|org|gov)/\S*", re.I)
# The buyer's own equipment: existing, to fit, repair, transport, mount on...
RE_BUYER_EQUIP = re.compile(
    r"\b(?:intended|existing|currently|owned|in-service|in\s+service"
    r"|compatib\w*|for\s+use\s+(?:with|on|in)|to\s+fit"
    r"|transport\w*|carry\w*|haul\w*|tow\w*|loading"
    r"|repair\w*|retrofit\w*|modif\w*|upgrad\w*|refurbish\w*|overhaul\w*"
    r"|increase\w*|improve\w*|install\w*\s+(?:in|on|into)"
    r"|mount\w*\s+(?:on|to|in)|existant\w*|réparation)\b", re.I)


def _defined_acronyms(docs):
    """Acronyms the tender spells out itself: never brands."""
    out = set()
    for d in docs:
        for m in RE_DEFINED.finditer(d["text"]):
            words, acro = m.group(1).split(), m.group(2)
            full = "".join(w[0] for w in words).upper()
            big = "".join(w[0] for w in words if w.lower() not in _SMALL).upper()
            if full.endswith(acro) or big.endswith(acro):
                out.add(acro.lower())
    return out


def _sentence_before(text, pos, limit=160):
    """The part of the sentence before a mention."""
    before = text[max(0, pos - limit):pos]
    cut = max(before.rfind(". "), before.rfind(";"), before.rfind("\n\n"),
              before.rfind(":"))
    return before[cut + 1:] if cut >= 0 else before


def _buyer_equipment(docs, hits):
    """Does the sentence before a mention say it is the buyer's own
    equipment? Returns those words, else None."""
    text_of = {d["document"]: d["text"] for d in docs}
    for h in hits:
        before = _sentence_before(text_of[h["document"]], h["pos"])
        if RE_BUYER_EQUIP.search(before):
            return _norm(before)[-120:]
    return None


# Who cleared a name, in words for the case page.
CLEARED_BY = {
    "OK": "rule: an equivalent is accepted",
    "OK_BLANKET_CLAUSE": "rule: a clause accepts equivalents for the whole "
                         "document",
    "OK_EQUIV_PRODUCTS_CLAUSE": "rule: the Equivalent Products clause",
    "OK_BUYER_EQUIPMENT": "rule: the buyer's own equipment",
    "OK_MAKE_LIST": "rule: one of a list of makes",
    "OK_APPROVED_LIST": "rule: one of a list of approved products",
    "OK_PLATFORM": "rule: the buyer's computer environment",
}


def _text_clearance(docs, name, hits, lines_of, window, window_before,
                    blanket, equiv_clause):
    """The first reason the text clears this name, else None.
    Order: or equivalent, clauses, buyer's equipment, lists, platform."""
    qualified = _qualified_anywhere(docs, name, window, window_before)
    if qualified:
        return {"status": "OK", "qualified_at": qualified}
    if blanket:
        return {"status": "OK_BLANKET_CLAUSE"}
    if equiv_clause:
        return {"status": "OK_EQUIV_PRODUCTS_CLAUSE"}
    equipment = _buyer_equipment(docs, hits)
    if equipment:
        return {"status": "OK_BUYER_EQUIPMENT", "buyer_equipment": equipment}
    texts = {d["document"]: d["text"] for d in docs}
    at = [(lines_of[h["document"]],
           texts[h["document"]].count("\n", 0, h["pos"]) + 1) for h in hits]
    if all(_in_approved_list(ls, n) for ls, n in at):
        return {"status": "OK_APPROVED_LIST"}
    if all(_in_make_list(ls, n) for ls, n in at):
        return {"status": "OK_MAKE_LIST"}
    if is_platform(name):
        return {"status": "OK_PLATFORM"}
    return None


def brands_without_equivalent(reference, text_dir=None, window=200,
                              window_before=80, offline=False, cache=None):
    """Level 1 for ONE tender -> findings, ok, unresolved, dropped.
    A finding is a hypothesis with its quote, never a verdict."""
    docs = tender_documents(reference, text_dir)
    if not docs:
        return {"reference": reference, "error": "no extracted text found",
                "documents": 0, "findings": [], "ok": [], "unresolved": []}
    cache = load_cache() if cache is None else cache
    blanket = False
    equiv_clause = False
    # 1. candidates in every file; one name in several files = one candidate
    per_brand = {}
    lines_of = {d["document"]: d["text"].split("\n") for d in docs}
    for d in docs:
        text = d["text"]
        clause = bool(RE_DOC_CLAUSE.search(text)) or accepts_equivalents(text)
        blanket = blanket or clause
        equiv_clause = equiv_clause or bool(
            RE_EQUIV_CLAUSE.search(text))
        # amendment: buyer's words only; other files: requirements section only
        view = amendment_view(text) if is_amendment(d) else \
            requirement_view(text)
        for c in _candidates(view):
            key = c["name"].lower()
            b = per_brand.setdefault(key, {"name": c["name"], "hits": []})
            for occ in c["occurrences"]:
                after = text[occ["end"]:occ["end"] + window]
                before = text[max(0, occ["pos"] - window_before):occ["pos"]]
                occ = dict(occ)
                occ["document"] = d["document"]
                occ["category"] = d["category"]
                occ["blanket_clause"] = clause
                occ["qualified"] = bool(RE_OR_EQUIV.search(after)
                                        or RE_EQUIV_TO.search(before))
                b["hits"].append(occ)
    # 2. drop the tender's own acronyms and names inside web addresses
    dropped = []
    acros = _defined_acronyms(docs)
    for key in [k for k in per_brand if k.split()[0] in acros]:
        dropped.append({"brand": per_brand.pop(key)["name"],
                        "decided_by": "rule: the tender's own acronym"})
    text_of = {d["document"]: d["text"] for d in docs}
    for key in list(per_brand):
        keep = []
        for h in per_brand[key]["hits"]:
            t = text_of[h["document"]]
            ls = t.rfind("\n", 0, h["pos"]) + 1
            le = t.find("\n", h["pos"])
            le = len(t) if le < 0 else le
            col = h["pos"] - ls
            if any(m.start() <= col < m.end()
                   for m in RE_URL.finditer(t[ls:le])):
                continue
            keep.append(h)
        if keep:
            per_brand[key]["hits"] = keep
        else:
            dropped.append({"brand": per_brand.pop(key)["name"],
                            "decided_by": "rule: part of a web address"})
    # 3. Wikidata: is it a company? (cached)
    wd = {k: verify_brand(b["name"], cache, offline)
          for k, b in per_brand.items()}
    # 4. each name: dropped, cleared (ok), unresolved (for the agent) or finding
    findings, ok, unresolved = [], [], []
    for key, b in per_brand.items():
        verdict = wd[key]
        hits = b["hits"]
        best = max(hits, key=_evidence_rank)
        row = {
            "brand": b["name"],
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
        if verdict is False:                  # not a brand: not a finding
            dropped.append({"brand": b["name"],
                            "decided_by": "Wikidata: not a brand"})
            continue
        clear = _text_clearance(docs, b["name"], hits, lines_of, window,
                                window_before, blanket, equiv_clause)
        if clear:
            row.update(clear, decided_by=CLEARED_BY[clear["status"]])
            if verdict is None:
                row["brand_unconfirmed"] = True
            ok.append(row)
        elif verdict is None:
            row["reason"] = "could not confirm this is a brand"
            row["decided_by"] = "Wikidata could not confirm a brand"
            unresolved.append(row)
        else:
            row["status"] = "BRAND_WITHOUT_EQUIVALENT"
            row["decided_by"] = ("rules: Wikidata confirms the brand, no "
                                 "equivalent accepted")
            findings.append(row)
    findings.sort(key=lambda r: -r["occurrences"])
    return {"reference": reference, "documents": len(docs),
            "blanket_clause": blanket, "equiv_products_clause": equiv_clause,
            "findings": findings, "ok": ok,
            "unresolved": unresolved, "dropped": dropped}


def main():
    """Command line: print one tender's level-1 result."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--tender", required=True, help="reference number")
    ap.add_argument("--text-dir", default=None)
    ap.add_argument("--offline", action="store_true",
                    help="use the cache only, no Wikidata calls")
    ap.add_argument("--json", action="store_true", help="print raw JSON")
    args = ap.parse_args()
    r = brands_without_equivalent(args.tender, args.text_dir,
                                  offline=args.offline)
    if args.json:
        print(json.dumps(r, indent=2))
        return
    if r.get("error"):
        sys.exit(f"{args.tender}: {r['error']}")
    print(f"\nTender {r['reference']}  ({r['documents']} documents)")
    if r["blanket_clause"]:
        print("  a blanket 'brand names are for reference only' clause is "
              "present")
    print(f"\n  FINDINGS ... {len(r['findings'])}")
    for f in r["findings"]:
        print(f"\n    {f['brand']}   {f['document']} p.{f['page']} "
              f"line {f['line_no']}")
        print(f"      {f['evidence'][:160]}")
        if f["occurrences"] > 1:
            print(f"      also at: {', '.join(f['locations'][:4])}"
                  + (" ..." if len(f["locations"]) > 4 else ""))
    print(f"\n  compliant brand mentions ... {len(r['ok'])}")
    if r["unresolved"]:
        print(f"  unconfirmed candidates ..... {len(r['unresolved'])}"
              "   (not reported as findings)")
    if not r["findings"]:
        print("\n  Nothing to report on level 1 for this tender.")


if __name__ == "__main__":
    main()
