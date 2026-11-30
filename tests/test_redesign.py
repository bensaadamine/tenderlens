"""
The 2026-11-01 changes, tested offline (no data, no network, no tokens):

  * M2: brand names only from the requirements section; what the agent is
    shown before its first step (what the tender buys, the buyer's-equipment
    sentences) and the supply test in its instructions;
  * M3: decisions shared by a group of spellings; no chained merges;
  * the incremental run's --reprocess.

    python -m tests.test_redesign
"""


from agents import prompts
import io
import os
import sys
import tempfile

from agents import m2_agent
from agents import m3_agent
from tools import documents

FAILS = 0


def check(name, ok):
    global FAILS
    print(("ok   " if ok else "FAIL ") + name)
    FAILS += 0 if ok else 1


# ------------------------------------------------------------------ M2
SPEC = """PART 1 GENERAL
The Contractor must deliver to 250 Howe Street, Suite 1400.
Questions from bidders will be answered by amendment.

ANNEX A - STATEMENT OF REQUIREMENT
1.1 The engine must be a Honda GX390 engine.
1.2 Length minimum 2.5 m.

ANNEX B - BASIS OF PAYMENT
Payment terms: Net 30 days.
"""


def test_m2():
    view = documents.requirement_view(SPEC)
    check("requirements view keeps ANNEX A, blanks the rest, same length",
          "Honda GX390" in view and "Howe Street" not in view
          and "Net 30" not in view and len(view) == len(SPEC))
    check("no requirements section: the whole document is kept",
          documents.requirement_view("Suite 1400\nHonda GX390") ==
          "Suite 1400\nHonda GX390")

    # what the agent is shown before its first step (2026-11-04)
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, "4110"))
    with io.open(os.path.join(tmp, "4110", "t-1__rfp.pdf.txt"), "w",
                 encoding="utf-8") as f:
        f.write("SCOPE\nThe simulator will be based on an existing wind\n"
                "turbine generator previously procured by NRC.\n"
                "Question 3: we already own a Honda pump?\nAnswer 3: no.\n"
                "ANNEX A\nGenerator Eocycle-C5000\n")
    text = m2_agent.TenderText("t-1", tmp)
    owned = text.owned()
    check("buyer's-equipment sentences are found, with the next line",
          "existing wind turbine generator previously procured by NRC"
          in owned)
    check("...but not inside a bidder's question", "Honda" not in owned)
    ctx = m2_agent.context(text, "Wind turbine simulator")
    check("the context says what the tender buys and what the buyer has",
          "What this tender buys: Wind turbine simulator" in ctx
          and "previously procured by NRC" in ctx)
    st = dict(reference="t-1", candidates=[{
        "id": 1, "name": "Eocycle", "document": "rfp.pdf", "line_no": 7,
        "evidence": "Generator Eocycle-C5000"}], open_ids=[1], verdicts={},
        context=ctx, history=[], steps=0, done=False, stop_reason="")
    check("the model sees the context before its first step",
          "previously procured by NRC" in m2_agent.render(st))
    check("the instructions carry the supply test; no facts tool",
          "must SUPPLY" in prompts.M2_SYSTEM
          and "facts" not in [t["name"] for t in m2_agent._tools()])


# ------------------------------------------------------------------ M3
def test_m3():
    from tests import test_m3_agent as fx
    tmp = tempfile.mkdtemp()
    g = fx.make_graph(tmp)
    index = m3_agent.AwardIndex(g)
    w, acc, other = ("AGILENT LABS SOLUTIONS", ["AGILENT TECHNOLOGIES"],
                     "TOWER DENTAL CLINIC")
    check("no chain: a postal code shared only with an accepted spelling "
          "is not enough", m3_agent.allowed_same(index, w, other, acc)
          is not None)

    path = os.path.join(tmp, "aliases.csv")
    m3_agent.save_aliases([{"winner": "AGILENT TECHNOLOGIES CANADA",
                            "name": "AGILENT TECHNOLOGIES", "verdict": "same",
                            "reason": "x", "decided_by": "agent",
                            "date": "2026-11-01"},
                           {"winner": "AGILENT TECHNOLOGIES CANADA",
                            "name": "TOWER DENTAL CLINIC",
                            "verdict": "different", "reason": "x",
                            "decided_by": "agent", "date": "2026-11-01"}],
                          path)
    ask = fx.scripted()
    out = m3_agent.aliases_for("AGILENT TECHNOLOGIES", g, ask=ask,
                               path=path, use_graph=False)
    check("a merged spelling that wins later reuses the group's decisions",
          "AGILENT TECHNOLOGIES CANADA" in out["same"]
          and "TOWER DENTAL CLINIC" in out["different"]
          and "AGILENT TECHNOLOGIES CANADA" not in out["asked"]
          and "TOWER DENTAL CLINIC" not in out["asked"])


# ------------------------------------------------------------------ stream
def test_reprocess():
    from agents import m1_screener
    from pipeline import stream as ts
    kb = ts.KB("9999", tempfile.mkdtemp())
    notices = {r: {m1_screener.C_UNSPSC: "99990000",
                   m1_screener.C_PUB: d}
               for r, d in (("t-1", "2025-02-01"), ("t-2", "2025-01-01"),
                            ("t-3", "2025-03-01"))}
    for ref, pile in (("t-1", "quarantine"), ("t-2", "quarantine"),
                      ("t-3", "base")):
        kb.append_event(reference=ref, run_id="r", event="processed",
                        status="watch", pile=pile)
    kb.append_event(reference="t-1", run_id="r", event="feedback",
                    status="confirmed", pile="quarantine")
    state = kb.state()
    q = ts.reprocess_list(kb, notices, "9999", state, ["quarantine"])
    check("--reprocess quarantine: quarantined tenders, the judged one kept",
          q == ["t-2"])
    a = ts.reprocess_list(kb, notices, "9999", state, ["all"])
    check("--reprocess all: every unjudged tender, oldest first",
          a == ["t-2", "t-3"])
    n = ts.reprocess_list(kb, notices, "9999", state, ["t-3", "nope"])
    check("--reprocess REF: named tenders of the category only", n == ["t-3"])


def main():
    test_m2()
    test_m3()
    test_reprocess()
    print(f"\n{FAILS} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
