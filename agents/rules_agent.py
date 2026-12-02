"""
THE RULES ASSISTANT - answers an auditor's question about the procurement
rules, only from the official texts, on a local model (Gemma via Ollama):

    1. SEARCH  the code searches the law texts with the question
               (tools/law_index.py)
    2. ANSWER  the model answers from those passages, with quotes

Kept in code: every quote must be, word for word, in a passage shown (one
retry otherwise); no model -> the passages found are shown instead.

    python tenderlens.py ask "Can a buyer split a purchase?"
"""

import argparse
import os
import sys

from agents import prompts
from tools import law_index, names


# passages given to the model
SHOWN = 6
# longest passage shown
PASSAGE_CHARS = 1200


# the answer's JSON shape
ANSWER_SCHEMA = {"type": "object", "properties": {
    "answer": {"type": "string"},
    "citations": {"type": "array", "maxItems": 4, "items": {
        "type": "object", "properties": {"id": {"type": "string"},
                                         "quote": {"type": "string"}},
        "required": ["id", "quote"]}},
    "not_found": {"type": "string"}}}


def show(p):
    """A passage as the model sees it."""
    return (f"[{p['id']}] {p['title']}" + (f" - {p['section']}"
                                           if p["section"] else "")
            + f"\n{p['text'][:PASSAGE_CHARS]}")


def quote_in(quote, text):
    """Are the quote's words in the passage, in order?"""
    return len(names.words(quote)) >= 3 and names.says(text, quote)


def check_citations(cits, index, shown):
    """The valid citations, and notes for the model on the others."""
    ok, notes = [], []
    for c in cits if isinstance(cits, list) else []:
        if not isinstance(c, dict):
            continue
        pid, q = str(c.get("id", "")).strip().strip("[]"), str(c.get("quote", ""))
        p = index.get(pid)
        if p is None or pid not in shown:
            notes.append(f"'{pid}' is not one of the passages shown")
        elif not quote_in(q, p["text"]):
            notes.append(f"the quote for '{pid}' is not in that passage, "
                         f"word for word")
        else:
            ok.append({"id": pid, "quote": q[:400], "title": p["title"],
                       "section": p["section"], "url": p["url"]})
    return ok, notes


def ask_rules(question, index=None, ask=None, model=True, cache_only=False,
              embed=None):
    """Answer one question: search, answer, check the quotes."""
    index = index or law_index.load()
    out = {"answer": "", "citations": [], "not_found": "", "passages": [],
           "steps": 0, "trace": [], "model": "",
           "stop_reason": "search only (no model)"}
    if not model:
        out["passages"] = index.search(question, SHOWN)
        return out
    if ask is None or embed is None:
        from tools import local_llm
        if ask is None:
            ask = lambda system, user: local_llm.ask_json(
                system, user, cache_only=cache_only, schema=ANSWER_SCHEMA)
            out["model"] = local_llm.model()
        if embed is None:
            embed = lambda *x: local_llm.embed(*x, cache_only=cache_only)
    try:
        index.attach_vectors(embed)
        qvec = embed([question], "query", None)[0]
    except Exception as e:
        out["trace"].append(f"search: keywords only ({str(e)[:120]})")
        qvec = None
    shown = index.search(question, SHOWN, qvec=qvec)
    out["passages"] = shown
    out["trace"].append("search: " + ", ".join(
        f"{p['id']} ({p.get('how', 'keywords')})" for p in shown))
    user = (f"QUESTION: {question}\n\nPASSAGES:\n\n"
            + "\n\n".join(show(p) for p in shown))
    ids = {p["id"] for p in shown}
    try:
        for attempt in (1, 2):
            reply = ask(prompts.RULES_ANSWER, user)
            out["steps"] += 1
            if reply.get("not_found") and not reply.get("answer"):
                out.update(not_found=str(reply["not_found"])[:300],
                           stop_reason="the texts do not say")
                out["trace"].append("answer: not found in the texts")
                return out
            ok, notes = check_citations(reply.get("citations"), index, ids)
            text = str(reply.get("answer", "")).strip()
            if text and ok and not notes:
                out.update(answer=text[:2000], citations=ok,
                           stop_reason="answered")
                out["trace"].append(f"answer: accepted, {len(ok)} quote(s) "
                                    f"checked")
                return out
            why = "; ".join(notes) or "no citation given"
            out["trace"].append(f"answer {attempt}: refused - {why}")
            user += (f"\n\nYOUR PREVIOUS ANSWER WAS REFUSED: {why}. Copy "
                     f"quotes exactly from the passages, or reply not_found.")
        out["stop_reason"] = "no answer with checked quotes"
    except Exception as e:
        out["stop_reason"] = f"model unavailable: {str(e)[:200]}"
    return out


def main():
    """The command: ask one question."""
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="+")
    ap.add_argument("--search-only", action="store_true")
    a = ap.parse_args()
    r = ask_rules(" ".join(a.question), model=not a.search_only,
                  cache_only=os.environ.get("TENDERLENS_OFFLINE") == "1")
    print(r["answer"] or r["not_found"] or r["stop_reason"], "\n")
    for c in r["citations"]:
        print(f"  \"{c['quote']}\"  ({c['title']} {c['section'] or ''})")
    if not r["answer"]:
        for p in r["passages"]:
            print(f"  [{p['id']}] {p['title']} - {p['section']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
