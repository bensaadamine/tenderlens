"""
M2 AGENT - letters the brand-like names the rules found in ONE tender.

    GOAL   one letter per name, with a quote:
             a not a brand   b a bidder is speaking   c the buyer's own
             equipment   d one of several brands   e an equivalent is
             accepted   f the bidder must SUPPLY this brand, no equivalent
    SHOWN  first, by code: what the tender buys and every sentence about
           equipment the buyer already has
    TOOLS  search, read, equivalents, wikidata, classify, finish

Only "f" becomes a finding. Kept in code: a verdict's quote must really be
in the document it names (an "f" quote must contain the brand); a name
without a valid letter stays unresolved - neither a finding nor a clearance.
"""


import re

from tools import brands
from tools import documents
from tools import names
from tools import wikidata

from agents import agent_loop

# the auditor's letters: only f becomes a finding
LETTERS = {
    "a": "not a brand",
    "b": "a bidder is speaking",
    "c": "the buyer's own equipment",
    "d": "one of several brands listed",
    "e": "an equivalent is accepted",
    "f": "brand required, no equivalent",
}
# model calls per tender at most
MAX_STEPS = 8
# lines shown on each side by the read tool
READ_RADIUS = 6
# lines shown by the search tool
SEARCH_HITS = 8
# lines around the given line where a quote is looked for first
QUOTE_WINDOW = 3
# longest tool result kept in the prompt
OBS_CHARS = 1500


class TenderText:
    """The tender's documents, line by line, with bidders' questions marked."""

    def __init__(self, reference, text_dir=None):
        """Read the tender's documents and mark the bidders' questions."""
        self.docs = {}
        self.bidder = {}
        self.pages = {}
        for d in documents.tender_documents(reference, text_dir):
            lines = d["text"].splitlines()
            self.docs[d["document"]] = lines
            page, pages = 1, []
            for raw in d["text"].splitlines(keepends=True):
                pages.append(page)
                page += raw.count("\f")
            self.pages[d["document"]] = pages
            self.bidder[d["document"]] = documents.question_mask(lines)

    def page_of(self, document, line):
        """The page a line is on."""
        pages = self.pages.get(document) or []
        return pages[line - 1] if 0 < line <= len(pages) else None

    def _tag(self, doc, i):
        """' [bidder question]' when a bidder wrote this line."""
        return " [bidder question]" if self.bidder[doc][i] else ""

    def search(self, text):
        """Tool: the lines containing a text."""
        needle = (text or "").strip().lower()
        if len(needle) < 2:
            return "error: give at least 2 characters to search"
        hits = []
        for doc, lines in self.docs.items():
            for i, line in enumerate(lines):
                if needle in line.lower():
                    hits.append(f"{doc} line {i + 1}{self._tag(doc, i)}: "
                                f"{_squash(line)[:200]}")
        if not hits:
            return f"no line contains '{text}'"
        more = len(hits) - SEARCH_HITS
        return "\n".join(hits[:SEARCH_HITS]) + (
            f"\n... and {more} more" if more > 0 else "")

    def read(self, document, line):
        """Tool: the lines around one line."""
        lines = self.docs.get(document)
        if lines is None:
            return (f"error: no document '{document}'. Documents: "
                    + ", ".join(self.docs))
        try:
            n = int(line)
        except (TypeError, ValueError):
            return "error: 'line' must be a number"
        lo, hi = max(1, n - READ_RADIUS), min(len(lines), n + READ_RADIUS)
        return "\n".join(f"{i}{self._tag(document, i - 1)}: "
                         f"{_squash(lines[i - 1])[:220]}"
                         for i in range(lo, hi + 1))

    def owned(self, limit=8):
        """The sentences saying the buyer already has or uses something."""
        hits = []
        for doc, lines in self.docs.items():
            skip = -1
            for i, line in enumerate(lines):
                if i == skip or self.bidder[doc][i] or \
                        not RE_OWNED.search(line):
                    continue
                nxt = ""
                if i + 1 < len(lines) and not self.bidder[doc][i + 1]:
                    nxt, skip = lines[i + 1], i + 1
                hits.append(f"{doc} line {i + 1}: "
                            f"{_squash(line + ' ' + nxt)[:220]}")
        if not hits:
            return "(none found)"
        more = len(hits) - limit
        return "\n".join(hits[:limit]) + (
            f"\n... and {more} more (search 'existing')" if more > 0 else "")

    def equivalents(self):
        """Tool: every sentence accepting an equivalent product."""
        pats = (brands.RE_OR_EQUIV, brands.RE_DOC_CLAUSE,
                brands.RE_EQUIV_CLAUSE, brands.RE_EQUIV_TO)
        hits = []
        for doc, lines in self.docs.items():
            for i, line in enumerate(lines):
                if any(p.search(line) for p in pats):
                    hits.append(f"{doc} line {i + 1}: {_squash(line)[:200]}")
        if not hits:
            return "no sentence in this tender accepts an equivalent"
        return "\n".join(hits[:12]) + (
            f"\n... and {len(hits) - 12} more" if len(hits) > 12 else "")

    def quote_found(self, document, line, quote):
        """The line where the quote really is, near the given line, else None."""
        lines = self.docs.get(document)
        parts = [_norm(p) for p in re.split(r"\.\.\.+|\u2026", quote or "")]
        parts = [p for p in parts if p]
        q = parts[0] if parts else ""
        if not lines or len(q) < 4:
            return None
        try:
            n = int(line)
        except (TypeError, ValueError):
            n = None
        spans = ([range(max(0, n - 1 - QUOTE_WINDOW),
                        min(len(lines), n + QUOTE_WINDOW))]
                 if n else []) + [range(len(lines))]
        for span in spans:
            idx = [i for i in span if _norm(lines[i])]
            if not _in_order(parts, _norm(" ".join(lines[i] for i in idx))):
                continue
            for i in idx:
                if q in _norm(lines[i]):
                    return i + 1
            for i in idx:
                if _norm(lines[i]) in q:
                    return i + 1
            return idx[0] + 1
        return None


# words saying the buyer already has or uses something
RE_OWNED = re.compile(
    r"\b(?:existing|currently\s+(?:own\w*|use[sd]?|in\s+use|installed|in\s+"
    r"service)|already\s+(?:own\w*|ha[sv]e?|installed|in\s+place)|owned\s+by|"
    r"(?:previously\s+)?procured\s+by|in\s+our\s+possession|our\s+current|"
    r"government[\s-]+furnished|compatible\s+with\s+(?:our|the\s+existing)|"
    r"existant\w*|actuellement)\b", re.I)


def _squash(s):
    """Spaces and line breaks reduced to one space."""
    return re.sub(r"\s+", " ", s or "").strip()


def _norm(s):
    """Lower case, letters and digits only, for comparing quotes."""
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _in_order(parts, text):
    """Is every piece found in the text, each after the one before?"""
    at = 0
    for p in parts:
        at = text.find(p, at)
        if at < 0:
            return False
        at += len(p)
    return True


# the agent's instructions (word for word: the saved answers depend on them)
SYSTEM = """You check public tenders for brand lock-in. Canadian trade
agreements allow a tender to name a brand only if it also accepts an
equivalent product. Rules found brand-like names in one tender; give each
one exactly one letter:

a  not a brand: the tender's own acronym, an ordinary word, a standard
   (ANSI, CSA, ISO, SAE...), part of a web address, a date, a payment term
   ("Net 30"), a material grade ("Hastelloy C-276"), a unit or abbreviation
b  a bidder is speaking: the text is inside a bidder's question
   (lines marked [bidder question])
c  the buyer's own equipment: the bidder does NOT supply this product -
   the purchase must fit, carry, transport, repair, upgrade, connect to,
   be controlled by or be based on something the buyer already has or uses
d  one of several brands listed as alternatives or for compatibility
e  the tender accepts an equivalent for it: "or equivalent" near it, above
   its table, or a general clause ("Products that are equivalent in form,
   fit, function and quality ... will be considered")
f  the bidder must SUPPLY this brand's product and no equivalent is
   accepted

Check before you answer: is this product what the tender BUYS (shown
below), or something the purchase must work with? Read the sentences about
equipment the buyer already has (shown below), read around the line, look at
the equivalence sentences, search other mentions. Give "f" only when the
bidder must supply that brand's product and no equivalent is accepted.

Steps are few. Letter the obvious candidates in your FIRST reply (several at
once), then investigate only the uncertain ones. On your last step you must
classify: anything without a letter stays unresolved.

Every verdict needs a quote copied exactly from the tender (a few words of
the line that justifies the letter) and the document and line it is on.

Reply with ONE JSON object and nothing else:
{"thought": "<one sentence>", "action": "<tool>", "args": {...}}

Tools:
search       {"text": "..."}                 lines containing the text
read         {"document": "...", "line": N}  the lines around line N
equivalents  {}                              every sentence accepting an equivalent
wikidata     {"name": "..."}                 is this name a company on Wikidata
classify     {"verdicts": [{"id": N, "letter": "a".."f", "quote": "...",
                            "document": "...", "line": N}]}
             several candidates at once is fine; obvious ones first
finish       {}                              stop; unlettered ones stay unresolved
"""


# tools whose repeated calls are refused
LOOKUPS = ("search", "read", "equivalents", "wikidata")


def render(state):
    """The prompt: the candidates left, what is lettered, what was done."""
    by_id = {c["id"]: c for c in state["candidates"]}
    left = MAX_STEPS - state["steps"]
    out = [f"Tender {state['reference']}. Steps left: {left}."]
    if state.get("context"):
        out += ["", state["context"]]
    gone = agent_loop.blocked(state["history"], LOOKUPS)
    if gone:
        out.append(f"No longer available, you repeated it: {', '.join(gone)}. "
                   f"Use another tool or classify.")
    if left == 1:
        out.append("LAST STEP: reply with 'classify' for every candidate "
                   "below, using what you have already read.")
    out += ["", "Candidates without a letter:"]
    for i in state["open_ids"]:
        c = by_id[i]
        out.append(f"  id {i}: \"{c['name']}\" - {c['document']} line "
                   f"{c['line_no']}: {_squash(c['evidence'])[:200]}")
    done = [f"  id {i} \"{by_id[int(i)]['name']}\": {v['letter']}"
            for i, v in state["verdicts"].items()]
    if done:
        out += ["", "Already lettered:"] + done
    out += agent_loop.history_text(
        state, "What you did so far (most recent last):", 200, OBS_CHARS)
    return "\n".join(out)


def _tools():
    """The tools as sent to the model."""
    from tools import llm
    t = llm.tool
    out = [
        t("search", "Lines of the tender containing a text.",
          {"text": {"type": "string"}}, ["text"]),
        t("read", "The lines around one line of one document.",
          {"document": {"type": "string"}, "line": {"type": "integer"}},
          ["document", "line"]),
        t("equivalents", "Every sentence of the tender accepting an "
                         "equivalent product."),
        t("wikidata", "Is this name a company on Wikidata.",
          {"name": {"type": "string"}}, ["name"]),
        t("classify", "Give candidates their letter a-f, each with a quote "
                      "copied exactly from the tender and its document and "
                      "line. Several at once is fine.",
          {"verdicts": {"type": "array", "items": {
              "type": "object",
              "properties": {"id": {"type": "integer"},
                             "letter": {"type": "string",
                                        "enum": list("abcdef")},
                             "quote": {"type": "string"},
                             "document": {"type": "string"},
                             "line": {"type": "integer"}},
              "required": ["id", "letter", "quote", "document", "line"]}}},
          ["verdicts"]),
        t("finish", "Stop; candidates without a letter stay unresolved."),
    ]
    return out


# the last call: letter now, no tools
FINAL_SYSTEM = SYSTEM.split("Check before you answer:")[0] + """You have finished investigating. Decide now from the lines already shown.
Give "f" only if nothing shown accepts an equivalent for it and it is not the
buyer's equipment.
Every verdict needs a quote copied exactly from those lines and the document
and line it is on. A candidate you cannot decide: leave it out.

Reply with ONE JSON object and nothing else:
{"verdicts": [{"id": N, "letter": "a".."f", "quote": "...",
               "document": "...", "line": N}]}
"""


def tools_for(text, candidates, online=False):
    """What each tool does, for one tender."""
    def wikidata_(state, args):
        """Tool: is this name a company on Wikidata?"""
        v = wikidata.verify_brand(str(args.get("name") or ""),
                                  offline=not online)
        return {True: "a company on Wikidata", False: "not a company on "
                "Wikidata", None: "unknown to Wikidata"}[v]

    def classify(state, args):
        """Tool: keep the model's letters that pass the checks."""
        obs, verdicts, open_ids = _classify(
            text, candidates, args.get("verdicts"), dict(state["verdicts"]),
            list(state["open_ids"]), state["steps"])
        return obs, {"verdicts": verdicts, "open_ids": open_ids}

    return {"search": lambda s, a: text.search(a.get("text")
                                               or a.get("query")),
            "read": lambda s, a: text.read(a.get("document") or a.get("path"),
                                           a.get("line")),
            "equivalents": lambda s, a: text.equivalents(),
            "wikidata": wikidata_, "classify": classify}


def _classify(text, candidates, items, verdicts, open_ids, step):
    """Check the model's letters: keep the good ones, say why the others are
    refused."""
    by_id = {c["id"]: c for c in candidates}
    if not isinstance(items, list) or not items:
        return ("error: 'verdicts' must be a non-empty list", verdicts,
                open_ids)
    notes = []
    for v in items:
        if not isinstance(v, dict):
            notes.append("refused: a verdict must be an object")
            continue
        try:
            cid = int(v.get("id"))
        except (TypeError, ValueError):
            notes.append(f"refused: bad id {v.get('id')!r}")
            continue
        letter = str(v.get("letter", "")).strip().lower()
        quote = str(v.get("quote", "")).strip()
        doc = str(v.get("document", "")).strip()
        if cid not in open_ids:
            notes.append(f"id {cid}: refused - not an open candidate")
            continue
        if letter not in LETTERS:
            notes.append(f"id {cid}: refused - letter must be a to f")
            continue
        line = text.quote_found(doc, v.get("line"), quote)
        if line is None:
            notes.append(f"id {cid}: refused - the quote is not in "
                         f"'{doc}' near line {v.get('line')}; copy it exactly")
            continue
        name = by_id[cid]["name"]
        if letter == "f" and not names.says(quote, name):
            notes.append(f"id {cid}: refused - an 'f' quote must contain "
                         f"the whole name '{name}'")
            continue
        verdicts[str(cid)] = {"letter": letter, "quote": quote,
                              "document": doc, "line": line, "step": step}
        open_ids = [i for i in open_ids if i != cid]
        notes.append(f"id {cid} \"{name}\": {letter} accepted")
    return "\n".join(notes), verdicts, open_ids


def context(text, title=""):
    """What the model is shown first: what the tender buys, what the buyer has."""
    return ("What this tender buys: " + (title or "(title not given)")
            + "\nIts documents: " + ", ".join(list(text.docs)[:6])
            + "\n\nSentences about equipment the buyer already has or uses:\n"
            + text.owned())


# the agent, as the engine runs it
SPEC = agent_loop.Spec(
    tag="m2_agent", system=SYSTEM, final_system=FINAL_SYSTEM, tools=_tools,
    final_action="classify", final_keys=("verdicts",),
    keep_final=("verdicts",), max_steps=MAX_STEPS, max_tokens=3000,
    lookups=LOOKUPS, all_done="every candidate lettered",
    no_json="error: your reply was not one JSON object with an 'action' - "
            "reply with JSON only")


def classify_tender(reference, candidates, ask=None, online=False,
                    text_dir=None, use_graph=True, title=""):
    """Letter every candidate of one tender: verdicts, unresolved, steps,
    trace."""
    cands = [dict(c, id=i + 1) for i, c in enumerate(candidates)]
    if not cands:
        return {"verdicts": [], "unresolved": [], "steps": 0,
                "stop_reason": "no candidates", "engine": "none",
                "models": {}, "trace": []}
    text = TenderText(reference, text_dir)
    state = {"reference": reference, "candidates": cands,
             "open_ids": [c["id"] for c in cands], "verdicts": {},
             "context": context(text, title)}
    state, engine, trace, models = agent_loop.run_agent(
        SPEC, state, render, tools_for(text, cands, online),
        is_open=lambda s: bool(s["open_ids"]), ask=ask, use_graph=use_graph)
    by_id = {c["id"]: c for c in cands}
    verdicts = [dict(by_id[int(i)], **v) for i, v in state["verdicts"].items()]
    for v in verdicts:
        v["page"] = text.page_of(v["document"], v["line"])
    return {"verdicts": verdicts,
            "unresolved": [by_id[i] for i in state["open_ids"]],
            "steps": state["steps"], "stop_reason": state["stop_reason"],
            "engine": engine, "models": models, "trace": trace}
