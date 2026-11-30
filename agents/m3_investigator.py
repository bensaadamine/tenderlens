"""
M3 - SUPPLIER HISTORY. For ONE tender, from the award file: who won it,
and does this buyer keep giving this category to that supplier?

    depth 1  the buyer's awards in the category, and the winner's share
    depth 2  only for a recurring winner: who else the supplier sells to -
             a market leader, or a supplier living off this buyer

Context, not evidence (decision 4): it adds to a case with a document
finding, never makes one. With the agent, the winner's other spellings
(agents/m3_agent.py) are counted as one company.
"""


import argparse
import collections
import json

from agents.evidence import Evidence, Finding
from tools.awards import (C_SOL_TENDER, C_UNSPSC_TENDER, find_award,
                          first_unspsc4, load_graph, norm_sol)


# a recurring winner gets at least this share of the buyer's awards...
REPEAT_SHARE = 0.5
# ...out of at least this many awards in the category
REPEAT_MIN = 3

class AgentUnavailable(RuntimeError):
    """The agent was asked for, but no model could answer."""


def pick_award(recs):
    """The tender's award: the newest row, and every distinct winner."""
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
    """The winner plus its other spellings."""
    return [sup] + [n for n in same if n != sup]


def investigate(reference, notice_row=None, graph=None, agent=False,
                spellings=None, on_outage="stop"):
    """M3 on one tender: its award, the winner's share, the supplier's other
    buyers."""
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

    same = list(spellings) if spellings is not None else []
    if agent and spellings is None:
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

    tot_s, n_buyers, dep = depth2(graph, a, names)
    trace.append(f"depth 2: supplier has {tot_s} award(s) across "
                 f"{n_buyers} buyer(s); {dep:.0%} from this buyer")
    award.update({"supplier_awards": tot_s, "supplier_buyers": n_buyers,
                  "supplier_dependency": round(dep, 3)})
    out["findings"].append(history_finding(a, grp, award, same, dep))
    return out


def depth1(graph, a, grp, names):
    """The buyer's awards in the category: total, to the winner, suppliers,
    share."""
    total = graph["bg"].get((a["buyer"], grp), 0)
    mine = sum(graph["bsg"].get((a["buyer"], n, grp), 0) for n in names)
    suppliers = len({a["supplier"] if s in names else s
                     for s in graph["bgs"].get((a["buyer"], grp), ())})
    return total, mine, suppliers, (mine / float(total) if total else 0.0)


def depth2(graph, a, names):
    """The supplier's awards: total, from how many buyers, share from this
    buyer."""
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
    """Spellings the M3 agent judged the same company."""
    from agents import m3_agent
    try:
        out = m3_agent.aliases_for(sup, graph, only=only)
    except Exception as e:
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
    """The command: M3 alone on one tender."""
    ap = argparse.ArgumentParser(description="M3 on one tender")
    ap.add_argument("--tender", required=True)
    a = ap.parse_args()
    from agents import m1_screener
    notices = m1_screener.load_notices()
    print(json.dumps(investigate(a.tender, notices.get(a.tender),
                                 load_graph()), indent=2, default=str))


if __name__ == "__main__":
    main()
