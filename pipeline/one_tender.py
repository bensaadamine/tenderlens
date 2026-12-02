"""
ONE TENDER - the four components on one tender.

run_one(ref) is the chain for ONE tender; pipeline/stream.py calls it for
every new tender against the knowledge base (the normal way to run the
system).

From the command line, one tender with every agent's reasoning:

    python tenderlens.py tender cb-258-72766150 [--online --agent ...]

The chain:

    M1 screen(notice)  ->  route + signals         (notice only, free)
    M2 audit(spec)     ->  brands, no equivalent   (documents)
    M3 investigate     ->  award, buyer->supplier  (award notices)
    M4 build_case      ->  alert / watch / close   (fuses, verifies, scores)

Each component works on one tender; batching belongs to the tools, so
the shared data - notices, awards - is loaded once here and handed to each
component.
"""


import argparse
import time

from agents import m1_screener
from agents import m2_spec_auditor
from agents import m3_investigator
from tools import awards
from agents import m4_case_builder
from agents import m4_checks
from pipeline import settings
from pipeline.settings import Settings


def load_shared(verbose=True):
    """(notices, method windows, awards)."""
    t = time.time()
    notices = m1_screener.load_notices()
    wstats = m1_screener.method_windows(notices)
    if verbose:
        print(f"notices: {len(notices):,} ({time.time()-t:.0f}s)")
    graph = awards.load_graph()
    if verbose and graph:
        print(f"awards: {graph['rows']:,} rows")
    elif verbose:
        print("awards: NOT LOADED (run: python tenderlens.py awards --fetch)")
    return notices, wstats, graph


# Notice types that never lead to a contract (a market survey, or a list of
# qualified suppliers for later purchases): no competition to audit, so the
# gate skips them.
NO_CONTRACT_TYPES = {"request for information", "request for supply arrangement"}


# Why an advance contract award notice is not an audit case: its supplier
# was named in advance, others could object, and none did.
ACAN_REASON = ("advance contract award notice: the supplier was announced in "
               "advance and other suppliers could object")


def no_contract_reason(row):
    """Why this tender cannot have a contract, or None."""
    row = row or {}
    status = (row.get(m1_screener.C_STATUS) or "").strip().lower()
    ntype = (row.get(m1_screener.C_NOTICE) or "").strip().lower()
    if status == "cancelled":
        return "the tender was cancelled"
    if status == "open":
        return "the tender is still open"
    if ntype in NO_CONTRACT_TYPES:
        return f"it is a {ntype}, which does not lead to a contract"
    return None


# What the gate decides, in words (not an audit case: cancelled, a request
# for information or supply arrangement, an advance award notice).
GATE = {
    "process": "awarded, with documents: an audit case",
    "not_audit": "not an audit case",
    "still_open": "still open: checked again on every run",
    "no_documents": "no documents to read",
    "award_not_found": "award not found: to check by hand",
}


def gate(ref, row, graph):
    """Read this tender or only record it? (decision, reason), from the
    notice, the extracted files and the award file - no text is read."""
    why = no_contract_reason(row)
    if why == "the tender is still open":
        return "still_open", why
    if why:
        return "not_audit", why
    if m1_screener.is_acan(row):
        return "not_audit", ACAN_REASON
    if not m1_screener.has_documents(ref):
        return "no_documents", "no documents held for this tender"
    recs, via = awards.find_award(ref, row, graph)
    if not recs:
        return ("award_not_found", "closed, documents held, but no award "
                "notice matches it in the award file")
    return "process", f"award found via {via}"


# Raised when --agent is on and no model answers; a run stops on them and
# the next run resumes from that tender.
AGENT_DOWN = (m2_spec_auditor.AgentUnavailable,
              m3_investigator.AgentUnavailable)


def run_one(ref, shared, s=None):
    """M1 to M4 on one tender -> its case. A tender with no contract to
    audit (cancelled, open, an advance award notice) is closed, its reason
    said."""
    s = s or Settings()
    notices, wstats, graph = shared
    m1 = m1_screener.screen(ref, notices, wstats)
    why_none = no_contract_reason(notices.get(ref))
    if m1.get("documents"):
        m2 = m2_spec_auditor.audit(ref, online=s.online, agent=s.agent,
                                   title=m1.get("title", ""),
                                   on_outage=s.on_outage)
    else:
        m2 = {"reference": ref, "readable": False, "findings": [],
              "trace": ["no documents held for this tender"]}
    if why_none:
        m3 = {"reference": ref, "available": False, "award": None,
              "findings": [], "trace": [f"skipped - {why_none}"]}
    else:
        m3 = m3_investigator.investigate(ref, notices.get(ref), graph,
                                         agent=s.m3_agent,
                                         on_outage=s.on_outage)
    if s.m4_checks and not why_none:
        hooks = m4_checks.default_hooks(ref, notices.get(ref), graph, m3,
                                        s.on_outage)
        case = m4_checks.check_case(ref, m1, m2, m3, hooks)
    else:
        case = m4_case_builder.build_case(m1, m2, m3)
    if why_none:
        case["route"] = "close"
        case["no_contract"] = why_none
        case["narrative"] = (f"Not an audit case: {why_none}, so there is no "
                             f"contract to audit. Read only to enrich the "
                             f"knowledge base.\n\n" + case["narrative"])
    elif m1_screener.is_acan(notices.get(ref)):
        case["route"] = "close"
        case["not_audit"] = ACAN_REASON
        case["narrative"] = (f"Not an audit case: {ACAN_REASON}.\n\n"
                             + case["narrative"])
    return case


def select(notices, group=None):
    """The notices of one family (all when no group), sorted."""
    out = []
    for ref, row in notices.items():
        code = awards.first_unspsc4(row.get(m1_screener.C_UNSPSC))
        if group and code != group:
            continue
        out.append(ref)
    return sorted(out)


def main():
    """Command line: one tender, with every component's reasoning."""
    ap = argparse.ArgumentParser(description="One tender, with every agent's "
                                 "reasoning. Whole categories: "
                                 "python tenderlens.py run.")
    ap.add_argument("tender", help="reference number, e.g. cb-258-72766150")
    settings.add_args(ap)
    a = ap.parse_args()
    s = Settings.from_args(a)

    shared = load_shared()
    try:
        c = run_one(a.tender, shared, s)
    except AGENT_DOWN as e:
        print(f"\nstopped: {e}")
        return 1
    print(f"\n{c['reference']}  ->  {c['route'].upper()}  "
          f"(score {c['score']})\n")
    print(c["narrative"])
    print()
    for x in c["claims"]:
        mark = "+" if x["verified"] else "?"
        print(f" {mark} [{x.get('agent')} {x['kind']} {x.get('points', 0)}pt] "
              f"{x['claim'][:110]}")
        if x.get("not_scored_because"):
            print(f"      not scored: {x['not_scored_because']}")
    print()
    for k in ("M1", "M2", "M3", "M4"):
        v = c["trace"].get(k)
        for line in ([v] if isinstance(v, str) else v or []):
            print(f"  {k}: {line}")


if __name__ == "__main__":
    main()
