"""
M2 SPEC AUDITOR - is a brand required without "or equivalent" in ONE
tender? The rules (tools/brands.py) find the names and clear them all when
the Equivalent Products clause is there; the local model (Gemma, on this
computer) says what each line speaking of an equivalent covers - code clears
the names on those lines - then letters the rest; the M2 agent
(agents/m2_agent.py) checks its findings and the names it left open. Each finding leaves with its quoted line, checked
against the document.

    from agents.m2_spec_auditor import audit
    audit("cb-258-72766150", online=True, agent=True)
"""



import re

from agents.evidence import Evidence, Finding
from tools import names
from agents import m2_agent, prompts
from tools import brands
from tools import documents
from tools import llm, local_llm


# The local model's answer: one letter per candidate (Ollama holds it to this).
LOCAL_SCHEMA = {
    "type": "object", "required": ["verdicts"],
    "properties": {"verdicts": {"type": "array", "items": {
        "type": "object", "required": ["id", "letter", "why"],
        "properties": {
            "id": {"type": "integer"},
            "letter": {"type": "string",
                       "enum": ["a", "b", "c", "d", "e", "f", "unsure"]},
            "why": {"type": "string"}}}}}}

# Candidates per local-model call: keeps the prompt within its context.
LOCAL_BATCH = 8

# Lines shown before and after a candidate's line.
LOCAL_BEFORE, LOCAL_AFTER = 3, 2

# Room for the local model's reasoning and its answer (1,200 cut answers short).
LOCAL_ROOM = 4000

# What a line speaking of an equivalent may cover, in words for the case.
SCOPES = {"lines": "its line(s)", "table": "its table",
          "tender": "the whole tender"}

# A negation in the quote: words that refuse cannot accept an equivalent.
RE_NEGATION = re.compile(r"\b(?:no|not|cannot|never|without|nor|aucune?|pas)\b"
                         r"|n['’]", re.I)

# A whole-tender quote must speak of brands or products.
RE_PRODUCT_WORD = re.compile(
    r"\b(?:brand|trade\s*name|manufacturer|make|product|item|model|marque"
    r"|produit|fabricant|article)s?\b", re.I)

# Defence's definition of equivalent standards: never a whole-tender clearance.
RE_STANDARD_DEFINITION = re.compile(
    r"\bstandards?\b|\bnormes?\b|substitutes\s+and\s+alternatives", re.I)

# The local model's answer: what each of those lines covers.
SCOPE_SCHEMA = {
    "type": "object", "required": ["phrases"],
    "properties": {"phrases": {"type": "array", "items": {
        "type": "object", "required": ["id", "scope", "quote"],
        "properties": {
            "id": {"type": "integer"},
            "scope": {"type": "string", "enum": list(SCOPES) + ["none"]},
            "lines": {"type": "array", "items": {"type": "integer"}},
            "quote": {"type": "string"}}}}}}

# Lines speaking of an equivalent per local-model call.
SCOPE_BATCH = 8

# Lines shown above and below: "or equivalent" often closes an item's lines.
SCOPE_BEFORE, SCOPE_AFTER = 6, 2


class AgentUnavailable(RuntimeError):
    """The agent was asked for, but no model could answer."""


def _llm_available():
    """Can a model answer (a key is set, or an offline replay)?"""
    return bool(llm.available()) or llm.offline()


def audit(reference, online=False, agent=False, title="", on_outage="stop"):
    """Audit one tender's specification: its brand findings, with their
    sources."""
    trace = []
    docs = documents.tender_documents(reference)
    if not docs:
        trace.append("no extracted text for this tender - nothing to read")
        return {"reference": reference, "readable": False, "findings": [],
                "level1": None, "trace": trace}
    trace.append(f"read {len(docs)} document(s)")
    l1 = run_level1(reference, online, agent, trace, title, on_outage)
    return _finish(reference, l1, trace, docs)


def run_level1(reference, online=False, agent=False, trace=None, title="",
               on_outage="stop", agent_only=None):
    """The rules on one tender, the local model on what they leave open,
    then the agent on its findings and what it leaves open."""
    trace = [] if trace is None else trace
    l1 = brands.brands_without_equivalent(reference)
    trace.append(f"rules: {len(l1.get('ok', []))} name(s) cleared by the "
                 f"Equivalent Products clause, "
                 f"{len(l1.get('unresolved', []))} left open")
    l1 = scope_pass(reference, l1, trace)
    l1 = local_pass(reference, l1, title, trace)
    if l1.get("unresolved") and not agent:
        trace.append("names left open stay open - neither a finding nor a "
                     "clearance (--agent resolves them)")
    if agent:
        if _llm_available():
            l1 = _agent_pass(reference, l1, online, trace, title,
                             on_outage, agent_only)
        elif on_outage == "stop":
            raise AgentUnavailable("no LLM key is set (GROQ_API_KEY in "
                                   ".env)")
        else:
            trace.append("--agent asked but no LLM key is set - rules only")
    return l1


def equivalence_phrases(text):
    """(document, line) of each line speaking of an equivalent; one shown
    within the lines around the previous one is not asked again."""
    out = []
    for doc, lines in text.docs.items():
        last = -SCOPE_AFTER - 1
        for i in brands.equivalence_lines(lines, text.bidder[doc]):
            if i > last + SCOPE_AFTER:
                out.append((doc, i))
                last = i
    return out


def scope_prompt(text, batch):
    """Each line speaking of an equivalent, whether it is in a table, and the
    lines around it (those speaking of one marked)."""
    parts = ["Lines that speak of an equivalent:"]
    for k, (doc, i) in batch:
        lines = text.docs[doc]
        table = " [in a table]" if documents.table_range(lines, i) else ""
        parts.append(f"\nid {k}: {doc} line {i + 1}{table}")
        for j in range(max(0, i - SCOPE_BEFORE),
                       min(len(lines), i + SCOPE_AFTER + 1)):
            mark = ">" if j == i or (j > i and brands.RE_EQUIV_WORDS.search(
                lines[j]) and not text.bidder[doc][j]) else " "
            parts.append(f" {mark}{j + 1}: "
                         f"{m2_agent._squash(lines[j])[:200]}")
    return "\n".join(parts)


def covered(text, doc, i, answer, rows):
    """The (document, line) pairs one answer covers, "tender", or None with
    the reason it is refused."""
    lines = text.docs[doc]
    lo, hi = max(0, i - SCOPE_BEFORE), min(len(lines), i + SCOPE_AFTER + 1)
    quote = documents._norm_quote(answer.get("quote"))
    if len(quote) < 4 or quote not in documents._norm_quote(
            " ".join(lines[lo:hi])):
        return None, "quote not in the lines shown"
    if RE_NEGATION.search(answer["quote"]):
        return None, "the quote refuses"
    scope = answer["scope"]
    if scope == "lines":
        nums = [n for n in answer.get("lines") or [] if lo < n <= hi]
        return {(doc, n) for n in nums or [i + 1]}, ""
    if scope == "tender":
        near = any(d == doc and abs(n - (i + 1)) <= 1
                   for r in rows for d, n in r["at"])
        if near or documents.table_range(lines, i):
            return None, "whole tender said of a line next to an item"
        if not RE_PRODUCT_WORD.search(answer["quote"]):
            return None, "whole tender said of words about no product"
        if RE_STANDARD_DEFINITION.search(answer["quote"]):
            return None, "whole tender said of the definition of standards"
        return "tender", ""
    span = documents.table_range(lines, i)
    if span is None:
        return None, "no table marked around the line"
    return {(doc, n + 1) for n in range(*span)}, ""


def scope_pass(reference, l1, trace):
    """The local model says what each line speaking of an equivalent
    covers; code clears the names on the lines it covers."""
    rows = l1.get("unresolved", [])
    if not rows:
        return l1
    text = m2_agent.TenderText(reference)
    phrases = list(enumerate(equivalence_phrases(text), 1))
    if not phrases:
        trace.append("no line speaks of an equivalent")
        return l1
    answers = {}
    try:
        for s in range(0, len(phrases), SCOPE_BATCH):
            batch = phrases[s:s + SCOPE_BATCH]
            reply = local_llm.ask_json(
                prompts.M2_SCOPE, scope_prompt(text, batch),
                cache_only=llm.offline(), schema=SCOPE_SCHEMA,
                num_predict=LOCAL_ROOM)
            ids = {k for k, _ in batch}
            answers.update({a.get("id"): a for a in reply.get("phrases", [])
                            if a.get("id") in ids})
    except local_llm.Unavailable as e:
        trace.append(f"local model: {e} - equivalence lines not read")
        return l1
    cleared, refused = {}, []
    for k, (doc, i) in phrases:
        a = answers.get(k) or {}
        if a.get("scope") not in SCOPES:
            continue
        lines, why = covered(text, doc, i, a, rows)
        if why:
            refused.append(f"{doc} line {i + 1}: {why}")
            continue
        for r in rows:
            if r["id"] not in cleared and (lines == "tender" or any(
                    tuple(x) in lines for x in r["at"])):
                cleared[r["id"]] = dict(
                    r, status="OK_EQUIV_" + a["scope"].upper(),
                    qualified_at=f"{doc} line {i + 1}",
                    decided_by=f"the local model: an equivalent is accepted "
                               f"for {SCOPES[a['scope']]} ('{a['quote'][:80]}"
                               f"', {doc} line {i + 1})")
    trace.append(f"local model ({local_llm.model()}): {len(phrases)} line(s) "
                 f"speak of an equivalent -> {len(cleared)} name(s) cleared, "
                 f"{len(refused)} answer(s) refused")
    trace.extend("  refused " + x for x in refused[:5])
    return dict(l1, ok=l1.get("ok", []) + list(cleared.values()),
                unresolved=[r for r in rows if r["id"] not in cleared])


def local_prompt(text, title, batch):
    """What the tender buys, then each candidate with the lines around it."""
    parts = [m2_agent.context(text, title), "", "Candidates:"]
    for c in batch:
        doc, n = c["document"], c["line_no"]
        lines = text.docs[doc]
        parts.append(f"\nid {c['id']}: \"{c['brand']}\" - {doc} line {n}")
        for i in range(max(1, n - LOCAL_BEFORE),
                       min(len(lines), n + LOCAL_AFTER) + 1):
            parts.append(f" {'>' if i == n else ' '}{i}{text._tag(doc, i - 1)}"
                         f": {m2_agent._squash(lines[i - 1])[:200]}")
    return "\n".join(parts)


def local_pass(reference, l1, title, trace):
    """The local model letters the names the rules left open: a drops a
    name, b-e clear it, f makes a finding, the rest stays open."""
    rows = l1.get("unresolved", [])
    if not rows:
        return l1
    text = m2_agent.TenderText(reference)
    letters = {}
    try:
        for i in range(0, len(rows), LOCAL_BATCH):
            batch = rows[i:i + LOCAL_BATCH]
            reply = local_llm.ask_json(
                prompts.M2_LOCAL, local_prompt(text, title, batch),
                cache_only=llm.offline(), schema=LOCAL_SCHEMA,
                num_predict=LOCAL_ROOM)
            ids = {r["id"] for r in batch}
            letters.update({v.get("id"): v.get("letter")
                            for v in reply.get("verdicts", [])
                            if v.get("id") in ids})
    except local_llm.Unavailable as e:
        trace.append(f"local model: {e} - names left open for the M2 agent")
    findings, ok, dropped, unresolved = [], [], [], []
    for r in rows:
        x = letters.get(r["id"])
        if x not in m2_agent.LETTERS:
            unresolved.append(dict(r, decided_by="the local model could not "
                                                 "decide" if x else
                                   "no answer from the local model"))
            continue
        said = f"the local model: {m2_agent.LETTERS[x]}"
        if x == "a":
            dropped.append({"brand": r["brand"], "letter": "a",
                            "decided_by": said})
        elif x == "f":
            findings.append(dict(r, status="BRAND_WITHOUT_EQUIVALENT",
                                 local_letter="f", decided_by=said))
        else:
            ok.append(dict(r, status=f"LOCAL_{x.upper()}", local_letter=x,
                           decided_by=said))
    trace.append(f"local model ({local_llm.model()}): {len(rows)} name(s) "
                 f"-> {len(findings)} finding(s), {len(dropped)} not a "
                 f"brand, {len(ok)} cleared, {len(unresolved)} left open")
    return dict(l1, findings=l1.get("findings", []) + findings,
                ok=l1.get("ok", []) + ok, unresolved=unresolved,
                dropped=l1.get("dropped", []) + dropped)


def _agent_pass(reference, l1, online, trace, title="", on_outage="stop",
                agent_only=None):
    """Let the M2 agent letter the local model's findings and what it left
    open."""
    rows = l1.get("findings", []) + l1.get("unresolved", [])
    held = []
    if agent_only is not None:
        held = [r for r in rows if not agent_only(reference, r["brand"])]
        rows = [r for r in rows if r not in held]
    if not rows:
        trace.append("agent: nothing for it to check")
        return l1
    cands = [{"name": r["brand"], "document": r["document"],
              "line_no": r["line_no"], "evidence": r["evidence"]}
             for r in rows]
    out = m2_agent.classify_tender(reference, cands, online=online,
                                   title=title)
    if on_outage == "stop" and out["stop_reason"].startswith("model"):
        raise AgentUnavailable(f"{reference}: {out['stop_reason']}")
    if out["steps"] == 0 and out["stop_reason"].startswith("model"):
        trace.append(f"agent could not start ({out['stop_reason']}) - "
                     f"rules' result kept")
        return l1
    findings, ok, unresolved = [], list(l1.get("ok", [])), []
    lettered = {v["id"]: v for v in out["verdicts"]}
    for i, r in enumerate(rows, 1):
        v = lettered.get(i)
        if v is None:
            unresolved.append(dict(r, decided_by="the M2 agent gave no "
                                                 "letter"))
            continue
        row = dict(r, document=v["document"], line_no=v["line"],
                   page=v["page"], evidence=v["quote"], agent_letter=v["letter"],
                   agent_reason=m2_agent.LETTERS[v["letter"]],
                   decided_by=f"the M2 agent: {m2_agent.LETTERS[v['letter']]}")
        if v["letter"] == "f":
            row["status"] = "BRAND_WITHOUT_EQUIVALENT"
            row["llm_reason"] = ("checked by the M2 agent: required, no "
                                 "equivalent accepted")
            findings.append(row)
        else:
            row["status"] = f"AGENT_{v['letter'].upper()}"
            ok.append(row)
    trace.append(f"agent ({out['engine']}, {out['steps']} step(s), "
                 f"{out['stop_reason']}; {_models(out)}): "
                 f"{len(rows)} candidate(s) -> "
                 f"{len(findings)} finding(s), "
                 f"{len(rows) - len(findings) - len(unresolved)} cleared, "
                 f"{len(unresolved)} unresolved")
    trace.extend("  agent " + t for t in out["trace"])
    for r in held:
        (findings if r in l1.get("findings", []) else unresolved).append(r)
    return dict(l1, findings=findings, ok=ok, unresolved=unresolved,
                agent={k: out.get(k) for k in ("steps", "stop_reason",
                                               "engine", "models")})


def _models(out):
    """Which model answered the agent, for the trace."""
    m = out.get("models") or {}
    return ", ".join(f"{k} x{v}" for k, v in sorted(m.items())) or \
        "no model call"


def merge_spellings(findings):
    """One finding per brand: a spelling joins a shorter one whose words it
    holds, in order ("DFS FormLabs" joins "Formlabs")."""
    hosts = []
    for f in sorted(findings, key=lambda f: len(names.words(f["brand"]))):
        w = names.words(f["brand"])
        host = next((h for hw, h in hosts if names.says(f["brand"],
                                                        h["brand"])), None)
        if host is None:
            hosts.append((w, dict(f)))
            continue
        host["also_written"] = host.get("also_written", []) + [f["brand"]]
        host["occurrences"] = (host.get("occurrences", 1)
                               + f.get("occurrences", 1))
        here = (f"{f.get('document')} p.{f.get('page')} l.{f.get('line_no')}"
                f" ('{f['brand']}': {str(f.get('evidence') or '')[:100]})")
        locs = host.get("locations") or [""]
        host["locations"] = locs[:1] + [here] + locs[1:]
    rows = [h for _w, h in hosts]
    order = {f["brand"]: i for i, f in enumerate(findings)}
    return sorted(rows, key=lambda r: order[r["brand"]])


def names_checked(l1):
    """Every brand name the tender raised, and who settled it."""
    out = []
    for key, result in (("findings", "finding"), ("unresolved", "open"),
                        ("ok", "cleared"), ("dropped", "dropped")):
        for r in l1.get(key) or []:
            out.append({"name": r["brand"], "result": result,
                        "status": r.get("status", ""),
                        "decided_by": r.get("decided_by", "")})
            out += [{"name": n, "result": "finding",
                     "status": r.get("status", ""),
                     "decided_by": f"counted once with '{r['brand']}'"}
                    for n in r.get("also_written") or []]
    return out


def _check_sources(findings, docs, trace):
    """Mark each finding's quote as found in the document, or not."""
    bad = 0
    for f in findings:
        s = f["source"]
        s["checked"] = bool(s.get("line")) and documents.quote_in_documents(
            docs, s.get("file"), s.get("line"))
        s["checked_how"] = ("words found in the tender's text by M2"
                            if s["checked"] else "words NOT found in the "
                            "tender's text")
        bad += bool(s.get("line")) and not s["checked"]
    if bad:
        trace.append(f"{bad} finding(s) quote words not found in the "
                     f"documents - they will not count")


def _finish(reference, l1, trace, docs=None):
    """Every finding with its source, ready for M4."""
    findings = []
    l1 = dict(l1, findings=merge_spellings(l1.get("findings", [])))

    for f in l1["findings"]:
        src = _l1_source(f)
        also = f.get("also_written") or []
        findings.append(Finding(
            kind="brand_without_equivalent", level=1,
            confidence="high" if f.get("llm_reason") else "medium",
            claim=f"Names '{f['brand']}'"
                  + (f" (also written {', '.join(repr(n) for n in also)})"
                     if also else "")
                  + f" without accepting an equivalent product "
                    f"({f.get('occurrences', 1)} mention(s))",
            brand=f["brand"], also_written=also,
            decided_by=f.get("decided_by", ""),
            detail=f.get("llm_reason") or "",
            source=src,
            line_no=f.get("line_no"), agent_letter=f.get("agent_letter"),
        ).to_dict())

    if docs is None:
        docs = documents.tender_documents(reference)
    _check_sources(findings, docs, trace)
    names = names_checked(l1)
    drop = [n for n in names if n["result"] == "dropped"]
    if drop:
        trace.append("dropped by the rules: " + "; ".join(
            f"{n['name']} ({n['decided_by']})" for n in drop[:20])
            + (f"; and {len(drop) - 20} more" if len(drop) > 20 else ""))
    return {"reference": reference, "readable": True,
            "level1": _slim_l1(l1),
            "findings": findings, "names": names, "trace": trace}


def _l1_source(f):
    """Where a brand finding is: document, page, line, quote."""
    return Evidence(file=f.get("document"),
                    where=f"page {f.get('page')}, line {f.get('line_no')}",
                    line=f.get("evidence"),
                    context=f.get("llm_quote") or None,
                    also_at=(f.get("locations") or [])[1:6])


def _slim_l1(l1):
    """The counts kept in the case: findings, cleared, unresolved."""
    return {"findings": len(l1.get("findings", [])),
            "ok": len(l1.get("ok", [])),
            "unresolved": len(l1.get("unresolved", [])),
            "agent": l1.get("agent")}


def agent_status(agent, trace):
    """Did the agent really judge this tender? (for the evaluation)"""
    if agent:
        stop = agent.get("stop_reason", "")
        return "incomplete: " + stop if stop.startswith("model") else "ran"
    for t in trace or []:
        if t.startswith("agent could not start"):
            return "did not run: " + t.split("(", 1)[-1].split(")")[0][:80]
        if t.startswith("agent: nothing"):
            return "ran (nothing to check)"
        if t.startswith("--agent asked but no LLM key"):
            return "did not run: no LLM key"
    return "ran (rules cleared everything)"
