"""
M4 CASE BUILDER - fuses what M1, M2 and M3 found about ONE tender into a
case: every claim with its source, a score, a route (alert / watch / close)
and the case page text.

    A claim counts only if its source can be opened and its words were
    checked; otherwise it is shown, unverified, and scores nothing.
    Only a brand required without an equivalent can make an ALERT. What the
    buyer declared (an advance notice, limited tendering) and context
    (supplier history, no trade agreement) rank a case but never make one.
    It never says "fraud": a person decides.

The weights are an ordering, not a probability: there is no ground truth
yet to fit them.
"""


from tools import names as names_

# points per kind of claim: an ordering, not a probability
WEIGHTS = {
    "brand_without_equivalent": 3,
    "brand_matches_winner": 3,
    "acan": 2,
    "limited_tendering_method": 2,
    "short_window": 1,
    "no_trade_agreement": 1,
    "recurring_supplier": 1,
    "dependent_supplier": 2,
}
# brand findings counted at most: five brands in one spec are one habit
CAPS = {"brand_without_equivalent": 2}
# points for an alert (from document findings alone), and for a watch
ALERT, WATCH = 5, 2
# most serious first
ROUTE_ORDER = {"alert": 0, "watch": 1, "close": 2}
# declared by the buyer: ranks a case, never queues it alone
DECLARED = {"acan", "limited_tendering_method"}
# context: ranks a case, never lifts it to watch
CONTEXT_ONLY = {"no_trade_agreement"}
# supplier history: scores only with a document finding
CONTEXT_KINDS = {"recurring_supplier", "dependent_supplier"}
# how the case page names each kind of reason
NATURE = {
    "acan": "Declared by the buyer",
    "limited_tendering_method": "Declared by the buyer",
    "short_window": "From the notice dates",
    "no_trade_agreement": "Context",
    "brand_without_equivalent": "Found in the documents",
    "brand_matches_winner": "Found in the documents + award",
    "recurring_supplier": "Award history",
    "dependent_supplier": "Award history",
}


def plain_text(c, award=None):
    """One plain sentence for a claim, for a reader who is not us."""
    k = c["kind"]
    who = (award or {}).get("supplier") or "a supplier it named"
    if k == "acan":
        return (f"The buyer announced in advance that it would give this "
                f"contract to {who} without an open competition (Advance "
                f"Contract Award Notice).")
    if k == "limited_tendering_method":
        return ("The buyer used a limited-tendering procedure: the contract "
                "was not opened to competition.")
    if k == "short_window":
        d, m = c.get("days"), c.get("median")
        if d is not None and m is not None:
            return (f"Bidders had {d:g} days to respond; tenders run the same "
                    f"way usually get {m:g}. A short window favours a bidder "
                    f"who already knew.")
        return "Bidders had an unusually short time to respond."
    if k == "no_trade_agreement":
        return ("The contract is not covered by any trade agreement, so the "
                "rule against naming brands does not apply.")
    if k == "brand_without_equivalent":
        b = c.get("brand") or "a brand"
        also = c.get("also_written") or []
        by = c.get("decided_by")
        return (f"The specification requires {b}"
                + (f" (also written {', '.join(also)})" if also else "")
                + " and does not accept an equivalent product"
                + (f" (settled by {by})" if by else "") + ".")
    return c.get("claim", "")


def _attached(src):
    """Does the claim carry a source a person can open (an origin and words)?"""
    if not src:
        return False
    origin = src.get("file") or src.get("where")
    return bool(origin) and bool(src.get("line"))


def _verified(src):
    """Attached, and its words checked against the source."""
    return _attached(src) and bool(src.get("checked"))


def build_case(m1, m2, m3, followups=None):
    """One tender's case: claims, score, route and page text."""
    award = (m3 or {}).get("award") or {}
    claims = collect_claims(m1, m2, m3)
    claims += winner_claims(m2, award)
    for c in claims:
        c["source_attached"] = _attached(c.get("source"))
        c["verified"] = _verified(c.get("source"))
    score, breakdown = score_claims(claims)
    route = decide_route(claims, score)
    return {
        "reference": (m1 or {}).get("reference") or (m2 or {}).get("reference"),
        "title": (m1 or {}).get("title", ""),
        "entity": (m1 or {}).get("entity", ""),
        "method": (m1 or {}).get("method", ""),
        "published": (m1 or {}).get("published", ""),
        "route": route,
        "score": score,
        "breakdown": breakdown,
        "claims": claims,
        "narrative": narrative_plain(route, claims, award, m2, followups),
        "followups": list(followups or []),
        "readable": bool((m2 or {}).get("readable")),
        "m2": {"names": (m2 or {}).get("names", []),
               "agent": ((m2 or {}).get("level1") or {}).get("agent")},
        "award": award or None,
        "trace": {"M1": f"route={(m1 or {}).get('route')}",
                  "M2": (m2 or {}).get("trace", []),
                  "M3": (m3 or {}).get("trace", [])},
    }


def collect_claims(m1, m2, m3):
    """Every claim of M1, M2 and M3, each marked with its component."""
    claims = []
    for s in (m1 or {}).get("signals", []):
        if s["weight"] == "info":
            continue
        claims.append({
            "agent": "M1", "kind": s["signal"], "level": 0,
            "confidence": "declared" if s["weight"] == "strong" else "weak",
            "days": s.get("days"), "median": s.get("median"),
            "claim": s["why"],
            "source": {"file": "tender notice (CanadaBuys feed)",
                       "where": s["signal"], "line": s["evidence"],
                       "context": None, "checked": True,
                       "checked_how": "copied from the notice field by M1"},
        })
    for agent, result in (("M2", m2), ("M3", m3)):
        claims += [dict(f, agent=agent)
                   for f in (result or {}).get("findings", [])]
    return claims


def winner_claims(m2, award):
    """M4's own check: is a required brand the company that won?"""
    winner = award.get("supplier")
    if not winner:
        return []
    others = [w for w in (award.get("winners") or []) if w != winner]
    names = [(winner, "")]
    names += [(n, f" (also written {n} in the award notices)")
              for n in award.get("other_spellings") or []]
    names += [(n, f"; {n} is one of the {len(others) + 1} suppliers "
                  f"it was awarded to") for n in others]
    out = []
    for f in (m2 or {}).get("findings", []):
        hit = next((h for h in names
                    if names_.part_of(f.get("brand"), h[0])), None)
        if f.get("kind") == "brand_without_equivalent" and hit and \
                _verified(f.get("source")):
            out.append({
                "agent": "M4", "kind": "brand_matches_winner", "level": 1,
                "confidence": "high",
                "claim": f"The specification names '{f['brand']}' "
                         f"without accepting an equivalent, and the "
                         f"contract was awarded to {winner}{hit[1]}.",
                "source": {"file": f["source"].get("file"),
                           "where": f["source"].get("where"),
                           "line": f["source"].get("line"),
                           "context": f"award: {winner} "
                                      f"{award.get('date', '')}",
                           "checked": f["source"].get("checked"),
                           "checked_how": f["source"].get("checked_how")},
            })
    return out


def score_claims(claims):
    """Points for each claim, and the case's total."""
    has_doc_evidence = any(c["verified"] and c.get("agent") in ("M2", "M4")
                           for c in claims)
    used = {"brand_without_equivalent": 0}
    breakdown, score = [], 0
    for c in claims:
        k = c["kind"]
        w = WEIGHTS.get(k, 0)
        why = None
        if not c["verified"]:
            w, why = 0, ("its words were not found in the source"
                         if c["source_attached"] else "no checkable source")
        elif k in CONTEXT_KINDS and not has_doc_evidence:
            w, why = 0, "context only - no document finding to attach to " \
                        "(decision 4)"
        elif k == "brand_without_equivalent":
            if used[k] >= CAPS[k]:
                w, why = 0, "cap reached - repetition is not corroboration"
            used[k] += 1
        c["points"] = w
        if why:
            c["not_scored_because"] = why
        score += w
        breakdown.append((k, w))
    return score, breakdown


def decide_route(claims, score):
    """Alert, watch or close."""
    can_alert = any(c["verified"] and c["kind"] in
                    ("brand_without_equivalent", "brand_matches_winner")
                    for c in claims)
    has_other = any(c.get("points") and c["kind"] not in DECLARED
                    and c["kind"] not in CONTEXT_ONLY
                    for c in claims)
    doc_score = sum(c.get("points") or 0 for c in claims
                    if c.get("agent") in ("M2", "M4"))
    if doc_score >= ALERT and can_alert:
        return "alert"
    bar = score - sum(c.get("points") or 0 for c in claims
                      if c["kind"] in CONTEXT_ONLY)
    if bar >= WATCH and has_other:
        return "watch"
    return "close"


# brand names listed on the case page
NAMES_SHOWN = 8
# how each brand name's outcome is written
NAME_RESULT = {"finding": "kept as a finding", "cleared": "cleared",
               "open": "not settled"}


def narrative_plain(route, claims, award, m2, followups=None):
    """The case page text."""
    for c in claims:
        c["plain"] = plain_text(c, award)
        c["nature"] = NATURE.get(c["kind"], "Context")
    scored = sorted([c for c in claims if c.get("points")],
                    key=lambda c: -c["points"])
    m2 = m2 or {}
    out = [_headline(route, scored)]
    if scored:
        out.append("\nWhy it is listed" if route != "close"
                   else "\nSignals on record")
        out += [f"- {c['plain']} ({c['nature']}.)" for c in scored[:6]]
    gaps = _gaps(m2, award)
    if gaps:
        out += ["\nWhat we could not check"] + [f"- {g}" for g in gaps]
    out += _names_checked(m2)
    if award and award.get("supplier"):
        out += ["\nSupplier history", _supplier_line(award, claims)]
    if followups:
        out.append("\nChecked again before ranking")
        out += [f"- {x['text']}" for x in followups]
    out.append("\nThese are hypotheses with evidence attached, not findings "
               "of wrongdoing. A person decides.")
    return "\n".join(out)


def _headline(route, scored):
    """The case page's first sentence, by route."""
    if route == "alert":
        return ("The competition on this contract does not appear to have "
                "been genuine.")
    if route == "watch":
        return "This contract is worth an auditor's review."
    if scored:
        return ("Not in the audit queue: the only signals are what the buyer "
                "declared on the notice, or context. Kept for ranking.")
    return ("No checkable signal suggests the competition on this "
            "contract was anything other than genuine.")


def _gaps(m2, award):
    """What could not be checked, in plain words."""
    gaps = []
    if not m2.get("readable"):
        gaps.append("No tender documents were published, so the "
                    "specification was not read.")
    else:
        un = (m2.get("level1") or {}).get("unresolved") or 0
        if un:
            gaps.append(f"{un} name(s) in the documents could not be "
                        f"confirmed as brands (needs the online check or the "
                        f"language model).")
    if not award:
        gaps.append("No award notice was found, so the winner is unknown.")
    return gaps


def _names_checked(m2):
    """The brand names the tender raised and who settled each."""
    names = [n for n in m2.get("names") or [] if n["result"] != "dropped"]
    dropped = len(m2.get("names") or []) - len(names)
    if not names:
        return []
    out = ["\nBrand names checked"]
    out += [f"- {n['name']}: {NAME_RESULT[n['result']]} - {n['decided_by']}"
            for n in names[:NAMES_SHOWN]]
    more = len(names) - NAMES_SHOWN
    if more > 0 or dropped:
        out.append("- " + "; ".join(
            ([f"{more} more"] if more > 0 else [])
            + ([f"{dropped} other name(s) dropped as not brands"]
               if dropped else []))
            + " (technical details)")
    return out


def _supplier_line(award, claims):
    """Who won, and the buyer's other suppliers in the category."""
    tot, mine = award.get("buyer_awards_in_group"), \
        award.get("to_this_supplier")
    sup = award["supplier"].rstrip(". ")
    others = [w for w in award.get("winners") or [] if w != award["supplier"]]
    line = f"- Awarded to {sup}."
    if others:
        line += (f" The award notices name {len(others)} other "
                 f"supplier(s) for this tender: " + "; ".join(others) + ".")
    if tot:
        line += (f" This buyer gave {tot} contract(s) in this category to "
                 f"{award.get('distinct_suppliers')} supplier(s); "
                 f"{sup} won {mine}.")
        if not any(c["kind"] in ("recurring_supplier", "dependent_supplier")
                   for c in claims):
            line += " No sign of a favoured supplier."
    if award.get("other_spellings"):
        line += (" Counted with its other spelling(s) in the award "
                 "notices: " + "; ".join(award["other_spellings"]) + ".")
    return line
