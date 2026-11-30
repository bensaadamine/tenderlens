"""
M3 INVESTIGATOR.

Builds the buyer -> supplier graph from CanadaBuys AWARD notices and answers,
for ONE tender: who won it, and is that a pattern?

    from agents.m3_investigator import investigate
    investigate("cb-258-72766150", notices, graph)

Get the data once, ON WINDOWS (canadabuys.canada.ca is blocked from the
agent's container and from the device shell):

    python tenderlens.py awards --fetch          # -> data/awards.csv
    python tenderlens.py awards --columns        # check what was detected

---------------------------------------------------------------- the stance

DECISION 4: market concentration is CONTEXT, NOT EVIDENCE. A department that
buys specialised trucks from the one dealer who sells them is not rigging
anything. So every M3 result is labelled weight="context", and M4 lets it
raise a case only alongside a finding from the documents - never alone.
What M3 adds is the second half of the classic pattern: a specification
narrowed to one product (M2) AND a buyer who keeps awarding to the same
supplier (M3) is a much stronger story than either half.

------------------------------------------------------------ the decisions

DEPTH 1, always: find this tender's award, its supplier, and what share of
this buyer's awards in this category went to that supplier.

DEPTH 2, only if depth 1 shows a recurring winner: look at the SUPPLIER's
other buyers. A supplier who wins everywhere is a market leader; a supplier
who lives off one buyer is a relationship. Same share at depth 1, opposite
meaning - which is why the agent goes the extra step only when it matters,
and records that it did.

"""


import argparse
import collections
import json
import sys

from agents.evidence import Evidence, Finding
from tools.awards import (C_SOL_TENDER, C_UNSPSC_TENDER, find_award,
                          first_unspsc4, load_graph, norm_sol)


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# The award is the NEWEST award row (ties: supplier name), and every
# distinct supplier of the tender is listed in award["winners"] - a standing
# offer or a split award has several. Taking the first matching row made the
# winner depend on the CSV's row order.

REPEAT_SHARE = 0.5   # this buyer gave at least half its awards in the
REPEAT_MIN = 3       # category to one supplier, over at least 3 awards

class AgentUnavailable(RuntimeError):
    """--agent was asked for, but no model could answer."""




def pick_award(recs):
    """(the award row taken as the tender's award, one row per distinct
    winner in the same order). Independent of the file's row order."""
    order = sorted(recs, key=lambda r: (r.get("supplier") or "",
                                        r.get("supplier_name") or ""))
    order.sort(key=lambda r: r.get("date") or "", reverse=True)
    winners, seen = [], set()
    for r in order:
        if r["supplier"] not in seen:
            seen.add(r["supplier"])
            winners.append(r)
    return order[0], winners


def _merged(graph, sup, same):
    """The winner plus the spellings the agent judged the same company."""
    return [sup] + [n for n in same if n != sup]


def investigate(reference, notice_row=None, graph=None, agent=False,
                spellings=None, on_outage="stop"):
    """M3 for ONE tender. Every result is weight='context' (decision 4).

    agent=True: the M3 agent first decides which other spellings in the
    award file are the same supplier (m3_agent.py); the counts below then
    treat them as one. The counting itself stays here, in code.
    on_outage: no model answering - "stop" raises AgentUnavailable (the run
    stops and resumes later, as for M2); "keep" counts the winner's
    spelling alone.

    spellings: normalised names already judged the same supplier (the M4
    agent asks the M3 agent for ALL of them, not only those that won from
    this buyer); used instead of asking the agent here."""
    trace = []
    if graph is None:
        trace.append("no award data (data/awards.csv) - run "
                     "`python tenderlens.py awards --fetch` on Windows")
        return {"reference": reference, "available": False,
                "award": None, "findings": [], "trace": trace}

    recs, via = find_award(reference, notice_row, graph)
    sol = norm_sol((notice_row or {}).get(C_SOL_TENDER))
    if not recs:
        trace.append(f"no award notice found for this tender (tried "
                     f"solicitation {sol or '-'} and reference)")
        return {"reference": reference, "available": True, "award": None,
                "findings": [], "trace": trace}

    a, winners = pick_award(recs)
    grp = a["group"] or first_unspsc4((notice_row or {}).get(C_UNSPSC_TENDER))
    trace.append(f"award found via {via}: {a['supplier_name']} "
                 f"({len(recs)} award row(s)"
                 + (f", {len(winners)} distinct suppliers: "
                    + "; ".join(w["supplier_name"] for w in winners)
                    if len(winners) > 1 else "") + ")")
    ask_agent = agent and spellings is None

    # DEPTH 1: this buyer's awards in the category, and the winner's share.
    # Only spellings that also won from this buyer in this category can
    # change the share - the others are not worth a model call (measured
    # 2026-10-26: 18 winners in 2510, 37 in 4110).
    same = list(spellings) if spellings is not None else []
    if ask_agent:
        same = _agent_aliases(
            a["supplier"], graph, trace,
            only=lambda n: graph["bsg"].get((a["buyer"], n, grp), 0) > 0,
            on_outage=on_outage)
    names = _merged(graph, a["supplier"], same)
    total, mine, suppliers, share = depth1(graph, a, grp, names)
    trace.append(f"depth 1: buyer awarded {total} contract(s) in group "
                 f"{grp or '?'}, {mine} to this supplier ({share:.0%}), "
                 f"{suppliers} distinct supplier(s)")
    award = {"supplier": a["supplier_name"], "buyer": a["buyer_name"],
             "value": a["value"], "date": a["date"], "group": grp,
             "buyer_awards_in_group": total, "to_this_supplier": mine,
             "share": round(share, 3), "distinct_suppliers": suppliers,
             "other_spellings": [graph["names"].get(n, n) for n in same],
             "supplier_key": a["supplier"], "spelling_keys": list(same),
             "winners": [w["supplier_name"] for w in winners],
             "match": via}
    out = {"reference": reference, "available": True, "award": award,
           "findings": [], "trace": trace,
           "agent": bool(agent or spellings is not None)}
    if not (total >= REPEAT_MIN and share >= REPEAT_SHARE):
        trace.append("depth 2 skipped - no recurring winner at depth 1")
        return out

    # DEPTH 2, only for a recurring winner: who ELSE does it sell to? The
    # same share means a market leader or a dependency; the answer is in the
    # supplier's other buyers - so now every spelling matters (decisions
    # already made are reused, not asked again).
    if ask_agent:
        same = _agent_aliases(a["supplier"], graph, trace,
                              on_outage=on_outage)
        names = _merged(graph, a["supplier"], same)
        award["other_spellings"] = [graph["names"].get(n, n) for n in same]
        award["spelling_keys"] = list(same)
    tot_s, n_buyers, dep = depth2(graph, a, names)
    trace.append(f"depth 2: supplier has {tot_s} award(s) across "
                 f"{n_buyers} buyer(s); {dep:.0%} from this buyer")
    award.update({"supplier_awards": tot_s, "supplier_buyers": n_buyers,
                  "supplier_dependency": round(dep, 3)})
    out["findings"].append(history_finding(a, grp, award, same, dep))
    return out


def depth1(graph, a, grp, names):
    """(the buyer's awards in the category, those to the winner under any
    of its names, how many suppliers, the winner's share)."""
    total = graph["bg"].get((a["buyer"], grp), 0)
    mine = sum(graph["bsg"].get((a["buyer"], n, grp), 0) for n in names)
    suppliers = len({a["supplier"] if s in names else s
                     for s in graph["bgs"].get((a["buyer"], grp), ())})
    return total, mine, suppliers, (mine / float(total) if total else 0.0)


def depth2(graph, a, names):
    """(the supplier's awards, from how many buyers, the share from this
    buyer)."""
    buyers = collections.Counter()
    for n in names:
        buyers.update(graph["sb"].get(n, {}))
    tot_s = sum(buyers.values())
    dep = buyers.get(a["buyer"], 0) / float(tot_s) if tot_s else 0.0
    return tot_s, len(buyers), dep


def history_finding(a, grp, award, same, dep):
    """The context finding: a recurring, or a dependent, supplier."""
    kind = ("dependent_supplier" if dep >= REPEAT_SHARE
            else "recurring_supplier")
    mine, total = award["to_this_supplier"], award["buyer_awards_in_group"]
    merged_note = (f"; counting {len(same)} other spelling(s) of the "
                   f"supplier: " + "; ".join(award["other_spellings"])
                   if same else "")
    return Finding(
        kind=kind, level=3, weight="context", confidence="medium",
        claim=(f"{a['buyer_name']} awarded {mine} of {total} "
               f"contracts in this category to {a['supplier_name']}"
               + (f", which draws {dep:.0%} of its awards from this "
                  f"buyer" if kind == "dependent_supplier" else "")),
        source=Evidence(
            file="award notices (CanadaBuys)",
            where=f"{mine} of {total} awards, group {grp}" + merged_note,
            line=f"{a['supplier_name']} <- {a['buyer_name']}",
            checked=True, checked_how="built from the award records"),
    ).to_dict()


def _agent_aliases(sup, graph, trace, only=None, on_outage="stop"):
    """Spellings the M3 agent judged to be the same supplier."""
    from agents import m3_agent
    try:
        out = m3_agent.aliases_for(sup, graph, only=only)
    except Exception as e:                 # no key, no provider
        out = {"same": [], "stop_reason": f"model unavailable: {e}",
               "steps": 0, "asked": [1], "trace": []}
    if out["stop_reason"].startswith("model") and out.get("asked"):
        if on_outage == "stop":
            raise AgentUnavailable(out["stop_reason"])
        trace.append(f"M3 agent could not run ({out['stop_reason'][:120]}) "
                     f"- winner's spelling counted alone")
        return []
    models = ", ".join(f"{k} x{v}" for k, v in
                       sorted((out.get("models") or {}).items()))
    trace.append(f"M3 agent ({out.get('engine', 'none')}, {out['steps']} "
                 f"step(s), {out['stop_reason']}"
                 + (f"; {models}" if models else "") + "): same supplier: "
                 + ("; ".join(out["same"]) or "none"))
    trace.extend("  M3 agent " + t for t in out.get("trace", []))
    return out["same"]


def main():
    ap = argparse.ArgumentParser(description="M3 on one tender")
    ap.add_argument("--tender", required=True)
    a = ap.parse_args()
    from agents import m1_screener
    notices = m1_screener.load_notices()
    print(json.dumps(investigate(a.tender, notices.get(a.tender),
                                 load_graph()), indent=2, default=str))


if __name__ == "__main__":
    main()
