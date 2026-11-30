"""
M4 CHECKS - before a case with a brand finding is ranked, in a fixed order:
    1. the M3 agent checks the winner's other spellings: the brand may be
       the winner's company under another name
    2. the winner's other awards whose title mentions the brand: shown to
       the auditor, never scored
then the rules score the case again (m4_case_builder). A tender without a
brand finding is never sent to a model.
"""


from agents import m4_case_builder as m4

# the winner's other awards shown per brand
AWARDS_SHOWN = 4
# the kind of finding the checks are for
BRAND = "brand_without_equivalent"


class Hooks:
    """The two follow-ups for one tender (tests pass fakes)."""

    def __init__(self, spellings=None, winner_awards=None):
        """Keep the two follow-ups."""
        self.spellings = spellings
        self.winner_awards = winner_awards


def default_hooks(reference, notice_row, graph, m3, on_outage="stop"):
    """The real follow-ups: the M3 agent and the award file."""
    from agents import m3_investigator as m3i
    key = ((m3 or {}).get("award") or {}).get("supplier_key")

    def spellings():
        """M3 again, counting every spelling the agent accepts."""
        trace = []
        same = m3i._agent_aliases(key, graph, trace, on_outage=on_outage)
        out = m3i.investigate(reference, notice_row, graph, spellings=same)
        out["trace"] = trace + out["trace"]
        return out

    own_sol = m3i.norm_sol((notice_row or {}).get(m3i.C_SOL_TENDER))

    def winner_awards(text, keys):
        """The winner's other awards whose title mentions a text."""
        needle = text.lower()
        recs = [r for n in [key] + list(keys or [])
                for r in graph["by_sup"].get(n, [])
                if needle in (r.get("title") or "").lower()
                and r.get("ref") != reference
                and not (own_sol and r.get("sol") == own_sol)]
        recs.sort(key=lambda r: r.get("date") or "", reverse=True)
        return {"count": len(recs),
                "lines": [f"{r.get('date') or '?'} | "
                          f"{(r.get('buyer_name') or '')[:40]} | "
                          f"{(r.get('title') or '')[:80]}"
                          for r in recs[:AWARDS_SHOWN]]}

    ok = bool(graph and key)
    return Hooks(spellings if ok else None, winner_awards if ok else None)


def _brand_findings(m2):
    """The verified brand findings."""
    return [f for f in (m2 or {}).get("findings", [])
            if f.get("kind") == BRAND and m4._verified(f.get("source"))]


def _winner(m3):
    """The winner's name."""
    return ((m3 or {}).get("award") or {}).get("supplier")


def _can_spell(m2, m3, case, hooks):
    """Worth asking for the winner's other spellings?"""
    return bool(hooks.spellings and _winner(m3)
                and not (m3 or {}).get("agent")
                and _brand_findings(m2)
                and not any(c["kind"] == "brand_matches_winner"
                            for c in case["claims"]))


def _searchable(m2, m3, hooks, done=()):
    """Brands worth looking for in the winner's other awards."""
    if not (hooks.winner_awards and _winner(m3)):
        return []
    return [f["brand"] for f in _brand_findings(m2)
            if f["brand"].lower() not in done]


def _spellings(hooks):
    """Check 1: the winner's other spellings."""
    new = hooks.spellings()
    sp = (new.get("award") or {}).get("other_spellings") or []
    text = ("The winner's other spellings in the award notices were checked: "
            + ("; ".join(sp) + " counted as the same company." if sp
               else "none is the same company."))
    return new, {"tool": "spellings", "result": sp, "text": text}, \
        ("same company: " + "; ".join(sp) if sp else "no other spelling "
         "is the same company")


def _winner_awards(m3, hooks, text):
    """Check 2: the winner's other awards mentioning a brand."""
    keys = ((m3 or {}).get("award") or {}).get("spelling_keys") or []
    res = hooks.winner_awards(text, keys)
    n, lines = res.get("count", 0), res.get("lines", [])
    page = (f"Other awards to the winner whose title mentions '{text}': "
            + (f"{n}, e.g. " + " / ".join(lines[:2]) if n else "none")
            + " (shown for the auditor, not scored).")
    obs = f"{n} award(s)" + ("\n" + "\n".join(lines) if lines else "")
    return {"tool": "winner_awards", "text_searched": text, "count": n,
            "lines": lines, "text": page}, obs


def check_case(reference, m1, m2, m3, hooks):
    """Build the case, run the checks in order, score again."""
    m2, m3 = m2 or {}, m3 or {}
    if not _brand_findings(m2):
        return mark(m4.build_case(m1, m2, m3), "fixed", [], "no brand finding")
    followups, trace = [], []

    case = m4.build_case(m1, m2, m3, followups)
    if _can_spell(m2, m3, case, hooks):
        m3, new, note = _spellings(hooks)
        followups.append(new)
        trace.append(f"spellings -> {note}")

    for brand in _searchable(m2, m3, hooks):
        new, note = _winner_awards(m3, hooks, brand)
        followups.append(new)
        trace.append(f"winner's awards mentioning '{brand}' -> "
                     f"{note.splitlines()[0]}")

    return mark(m4.build_case(m1, m2, m3, followups), "fixed", trace,
                f"{len(trace)} check(s)" if trace else "nothing to check")


def mark(case, mode, trace, note):
    """Record on the case what the checks did."""
    case["m4_checks"] = {"mode": mode, "checks": len(trace), "note": note}
    case["trace"]["M4"] = [f"checks ({mode}): {note}"] + trace
    return case
