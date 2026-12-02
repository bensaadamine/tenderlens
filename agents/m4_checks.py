"""
M4 CHECKS - before a case with a brand finding is ranked: the winner's
other awards whose title mentions the brand are shown to the auditor, never
counted. The winner's other spellings are checked by the M3 agent itself
(--m3-agent). A tender without a brand finding is never checked.
"""


from agents import m4_case_builder as m4

# the winner's other awards shown per brand
AWARDS_SHOWN = 4
# the kind of finding the checks are for
BRAND = "brand_without_equivalent"


def award_finder(reference, notice_row, graph, m3):
    """The look-up in the award file: (text, spellings) -> the winner's
    other awards whose title mentions the text; None without a winner."""
    from agents import m3_investigator as m3i
    key = ((m3 or {}).get("award") or {}).get("supplier_key")
    if not (graph and key):
        return None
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
    return winner_awards


def _brand_findings(m2):
    """The verified brand findings."""
    return [f for f in (m2 or {}).get("findings", [])
            if f.get("kind") == BRAND and m4._verified(f.get("source"))]


def _winner(m3):
    """The winner's name."""
    return ((m3 or {}).get("award") or {}).get("supplier")


def _winner_awards(m3, find, text):
    """The winner's other awards mentioning a brand."""
    keys = ((m3 or {}).get("award") or {}).get("spelling_keys") or []
    res = find(text, keys)
    n, lines = res.get("count", 0), res.get("lines", [])
    page = (f"Other awards to the winner whose title mentions '{text}': "
            + (f"{n}, e.g. " + " / ".join(lines[:2]) if n else "none")
            + " (shown for the auditor, not counted).")
    obs = f"{n} award(s)" + ("\n" + "\n".join(lines) if lines else "")
    return {"tool": "winner_awards", "text_searched": text, "count": n,
            "lines": lines, "text": page}, obs


def check_case(reference, m1, m2, m3, find):
    """Build the case, show the winner's other awards for each brand."""
    m2, m3 = m2 or {}, m3 or {}
    if not _brand_findings(m2):
        return mark(m4.build_case(m1, m2, m3), "fixed", [], "no brand finding")
    followups, trace = [], []
    if find and _winner(m3):
        for f in _brand_findings(m2):
            new, note = _winner_awards(m3, find, f["brand"])
            followups.append(new)
            trace.append(f"winner's awards mentioning '{f['brand']}' -> "
                         f"{note.splitlines()[0]}")
    return mark(m4.build_case(m1, m2, m3, followups), "fixed", trace,
                f"{len(trace)} check(s)" if trace else "nothing to check")


def mark(case, mode, trace, note):
    """Record on the case what the checks did."""
    case["m4_checks"] = {"mode": mode, "checks": len(trace), "note": note}
    case["trace"]["M4"] = [f"checks ({mode}): {note}"] + trace
    return case
