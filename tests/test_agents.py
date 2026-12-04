"""
Tests for the rules M3 and M4 claim to enforce. No data needed - builds a
synthetic award file and synthetic agent outputs.

    python -m tests.test_agents

Each check is one sentence of the design stated as a test. If one fails, the
module's docstring is lying about what it does.
"""


import csv
import os
import sys
import tempfile

from agents import m1_screener
from agents import m3_investigator as m3
from tools import awards
from agents import m4_case_builder as m4

FAILS = 0


def check(name, cond):
    global FAILS
    FAILS += not cond
    print(("ok   " if cond else "FAIL ") + name)


def awards_file(path, rows=None):
    h = ["title-titre-eng", "referenceNumber-numeroReference",
         "solicitationNumber-numeroSollicitation",
         "supplierLegalName-nomLegalFournisseur-eng",
         "supplierLegalName-nomLegalFournisseur-fra",
         "contractingEntityName-nomEntitContractante-eng",
         "contractingEntityName-nomEntitContractante-fra",
         "totalContractValue-valeurTotaleContrat",
         "contractAwardDate-dateAttributionContrat", "unspsc"]
    dnd = "Department of National Defence"
    rows = rows or [
        ("Crane truck", "A1", "W8476-001", "PALFINGER INC.", "x", dnd, "x", "250000",
         "2025-03-01", "25101900"),
        ("Crane truck", "A2", "W8476-002", "Palfinger Inc", "x", dnd, "x", "180000",
         "2025-06-01", "25101900"),
        ("Crane truck", "A3", "W8476-003", "PALFINGER INC.", "x", dnd, "x", "90000",
         "2025-09-01", "25101900"),
        ("Crane truck", "A4", "W8476-004", "Other Cranes Ltd", "x", dnd, "x", "70000",
         "2025-10-01", "25101900"),
        # the same award re-published with an amendment
        ("Crane truck", "A4", "W8476-004", "Other Cranes Ltd", "x", dnd, "x", "70000",
         "2025-10-02", "25101900"),
        ("Crane truck", "A5", "X-9", "PALFINGER INC.", "x", "City of Ottawa", "x", "50000",
         "2024-01-01", "25101900"),
    ]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(h)
        w.writerows(rows)


def main():
    tmp = os.path.join(tempfile.mkdtemp(), "awards.csv")
    awards_file(tmp)

    print("M3 investigator")
    g = awards.load_graph(tmp)
    check("an award re-published with an amendment counts once",
          g["bg"][("DEPARTMENT OF NATIONAL DEFENCE", "2510")] == 4)
    check("'PALFINGER INC.' and 'Palfinger Inc' are one supplier",
          g["bsg"][("DEPARTMENT OF NATIONAL DEFENCE", "PALFINGER",
                    "2510")] == 3)
    notice = {"solicitationNumber-numeroSollicitation": "w8476-002",
              "unspsc": "25101900", "title-titre-eng": "Crane truck"}
    r = m3.investigate("cb-x", notice, g)
    check("joins on solicitation number, case-insensitive",
          bool(r["award"]) and r["award"]["supplier"] == "Palfinger Inc")
    check("recurring winner found (3 of 4) and judged dependent "
          "(3 of its 4 awards from this buyer)",
          bool(r["findings"]) and
          r["findings"][0]["kind"] == "dependent_supplier")
    other = dict(notice, **{"title-titre-eng": "Paving project"})
    check("a reused solicitation number with an unrelated title is not "
          "the award", awards.find_award("cb-x", other, g) == ([], ""))
    check("depth 2 ran and the trace says so",
          any("depth 2" in t for t in r["trace"]))
    check("M3 findings are context, not evidence (decision 4)",
          r["findings"][0]["weight"] == "context")
    r0 = m3.investigate("cb-x", {"solicitationNumber-numeroSollicitation":
                                 "NOPE"}, g)
    check("no award found -> no finding, no error",
          r0["award"] is None and r0["findings"] == [])
    check("no award file -> M3 unavailable, pipeline continues",
          m3.investigate("cb-x", {}, None)["available"] is False)

    # Audit finding 2026-11-01: the winner depended on the file's row order
    split = [("Dump trucks", "S1", "W-SPLIT", "Alpha Trucks Ltd", "x", "DND", "x", "1",
              "2025-01-10", "25101900"),
             ("Dump trucks", "S2", "W-SPLIT", "Bravo Trucks Ltd", "x", "DND", "x", "1",
              "2025-03-05", "25101900")]
    picks = []
    for order in (split, split[::-1]):
        p2 = os.path.join(tempfile.mkdtemp(), "awards.csv")
        awards_file(p2, order)
        a = m3.investigate("cb-s", {"solicitationNumber-numeroSollicitation":
                                    "W-SPLIT", "title-titre-eng": "Dump trucks"}, awards.load_graph(p2))["award"]
        picks.append((a["supplier"], a["winners"]))
    check("the winner no longer depends on the file's row order",
          picks[0] == picks[1] and picks[0][0] == "Bravo Trucks Ltd")
    check("every supplier of a split award is listed, newest first",
          picks[0][1] == ["Bravo Trucks Ltd", "Alpha Trucks Ltd"])

    print("\nM4 case builder")
    m1 = {"reference": "cb-x", "title": "Crane truck", "signals": [],
          "route": "close"}
    src = {"file": "rfp.pdf", "where": "page 3, line 40",
           "line": "The crane must be Palfinger model PK11001;",
           "checked": True}
    l1 = {"level": 1, "kind": "brand_without_equivalent",
          "confidence": "medium", "claim": "Names 'Palfinger'",
          "brand": "Palfinger", "source": src}

    c = m4.build_case(m1, {"readable": True, "findings": [l1]}, r)
    kinds = {x["kind"] for x in c["claims"]}
    check("brand named in the spec == awarded supplier -> cross-check",
          "brand_matches_winner" in kinds)
    check("context is shown on the case",
          "dependent_supplier" in kinds and "Award history" in c["narrative"])
    check("level 1 + winner match + context -> ALERT", c["route"] == "alert")
    check("the narrative never says 'fraud' (decision 3)",
          "fraud" not in c["narrative"].lower())

    c1 = m4.build_case(m1, {"readable": True, "findings": [l1]}, None)
    check("ONE unqualified brand alone -> WATCH, not ALERT",
          c1["route"] == "watch")

    c2 = m4.build_case(m1, {"readable": True, "findings": []}, r)
    check("context alone makes no case (decision 4)",
          c2["brands"] == 0 and c2["route"] == "close")

    l2 = {"level": 2, "kind": "extreme_threshold", "confidence": "low",
          "claim": "x", "source": {"file": "f", "where": "s", "line": "q",
                                   "checked": True}}
    c3 = m4.build_case(m1, {"readable": True, "findings": [l2, dict(l2)]},
                       None)
    check("a kind M4 does not score (old level-2 claims) makes no case",
          c3["route"] == "close")

    nosrc = dict(l1, source={"file": "rfp.pdf", "where": "p1",
                             "line": None})
    c4 = m4.build_case(m1, {"readable": True, "findings": [nosrc]}, None)
    check("a claim with no quoted line is unverified and counts for nothing",
          c4["route"] == "close" and c4["claims"][0]["verified"] is False)

    unchecked = dict(l1, source=dict(src, checked=False))
    c6 = m4.build_case(m1, {"readable": True, "findings": [unchecked]}, None)
    check("a quote not found in its document is unverified, counts for "
          "nothing", c6["route"] == "close"
          and c6["claims"][0]["source_attached"]
          and not c6["claims"][0]["verified"]
          and "not found" in c6["claims"][0]["unverified_because"])

    alpha = dict(l1, brand="Alpha")
    split_m3 = {"award": {"supplier": "Bravo Trucks Ltd",
                          "winners": ["Bravo Trucks Ltd", "Alpha Trucks Ltd"]},
                "findings": []}
    c8 = m4.build_case(m1, {"readable": True, "findings": [alpha]}, split_m3)
    check("a brand matching one of several winners -> brand = winner",
          any(x["kind"] == "brand_matches_winner"
              and "one of the 2 suppliers" in x["claim"]
              for x in c8["claims"]) and c8["route"] == "alert")

    from tools import documents as m2a
    docs = [{"document": "rfp.pdf",
             "text": "ANNEX A\nThe crane must be\nPalfinger model PK11001;\n"},
            {"document": "amd.pdf", "text": "Question 1: other text"}]
    check("M2 checks a quote against its document, across line breaks",
          m2a.quote_in_documents(docs, "rfp.pdf",
                                 "The crane must be Palfinger model PK11001;"))
    check("words not in the tender are not checked",
          not m2a.quote_in_documents(docs, "rfp.pdf",
                                     "The crane must be a Liebherr"))
    check("a quote cut with '...' needs every piece, in order",
          m2a.quote_in_documents(docs, "rfp.pdf", "The crane ... PK11001")
          and not m2a.quote_in_documents(docs, "rfp.pdf",
                                         "PK11001 ... The crane"))
    check("a document named another way: the tender's other texts are read",
          m2a.quote_in_documents(docs, "RFP (1).pdf", "Palfinger model"))

    many = [dict(l1, brand=f"B{i}") for i in range(5)]
    c5 = m4.build_case(m1, {"readable": True, "findings": many}, None)
    check("2 or more lock-in brands -> ALERT",
          c5["route"] == "alert" and c5["brands"] == 5)

    notice = {"reference": "cb-x", "signals": [
        {"signal": "short_window", "weight": "weak", "why": "w",
         "evidence": "11 days"},
        {"signal": "no_trade_agreement", "weight": "weak", "why": "w",
         "evidence": "*None"}]}
    c7 = m4.build_case(notice, {"readable": False, "findings": []}, None)
    check("a short window + no trade agreement -> CLOSE, shown on the case",
          c7["route"] == "close" and "From the notice dates" in c7["narrative"]
          and "Context" in c7["narrative"])
    check("M1 no longer declares advance notices or limited tendering",
          not hasattr(m1_screener, "RE_LIMITED")
          and "acan" not in m4.NATURE)

    # ---- one way to read names (tools/names.py), three explicit rules
    from tools import names
    check("M2's quote check: the whole name, word after word",
          names.says("The engine must be a General Electric 7FA", "General "
                     "Electric")
          and not names.says("The engine must be General Motors",
                             "General Electric")
          and not names.says("a large engine", "GE")
          and names.says("1 x Knapheide KSS-96 body", "Knapheide KSS"))
    check("merging: a spelling holds the shorter one's words, in order",
          names.says("FormLabs Form", "Formlabs")
          and names.says("DFS FormLabs", "Formlabs")
          and not names.says("General Motors", "General Electric"))

    # ---- brand = winner: every word of the brand, not its first one
    check("a brand matches its maker, every word: Ford, Zurich Instruments",
          names.part_of("Ford", "FORD MOTOR COMPANY OF CANADA")
          and names.part_of("Zurich Instruments", "ZURICH INSTRUMENTS AG"))
    check("a shared first word is not identity: General Electric vs "
          "General Motors", not names.part_of("General Electric",
                                                  "GENERAL MOTORS OF CANADA"))
    check("a short identifier counts: GE Healthcare is not Siemens "
          "Healthcare", not names.part_of("GE Healthcare",
                                              "SIEMENS HEALTHCARE LIMITED")
          and names.part_of("GE Healthcare", "GE HEALTHCARE CANADA INC"))
    ge = {"kind": "brand_without_equivalent", "brand": "General Electric",
          "claim": "x", "level": 1,
          "source": {"file": "01_rfp.pdf", "where": "p1", "line": "GE",
                     "checked": True}}
    c = m4.build_case({"reference": "t", "signals": []},
                      {"readable": True, "findings": [ge]},
                      {"award": {"supplier": "GENERAL MOTORS OF CANADA"},
                       "findings": []})
    check("...so General Electric required, General Motors won: watch, "
          "not alert", c["route"] == "watch"
          and not any(x["kind"] == "brand_matches_winner"
                      for x in c["claims"]))

    # ---- what M2 and M3 hand to M4 (agents/evidence.py)
    from agents.evidence import Evidence, Finding
    d = Finding(kind="brand_without_equivalent", level=1, claim="c",
                source=Evidence(file="01_rfp.pdf", where="p1", line="x"),
                brand="Honda").to_dict()
    check("a finding travels as a plain dict; empty fields left out",
          d["source"] == {"file": "01_rfp.pdf", "where": "p1", "line": "x"}
          and "agent_letter" not in d and d["brand"] == "Honda")
    try:
        Finding(kind="k", level=1, claim="c", source=None, brnad="typo")
        typo = False
    except TypeError:
        typo = True
    check("a misspelt field fails at once", typo)

    # ---- M2: one brand written several ways is one finding
    from agents import m2_spec_auditor as m2s
    rows = [{"brand": "FormLabs Form", "occurrences": 1, "agent_letter": "f",
             "document": "01_rfp.pdf", "page": 9, "line_no": 2642,
             "evidence": "DFS - Formlabs form - 3D Resin printer",
             "decided_by": "the M2 agent: brand required, no equivalent"},
            {"brand": "Formlabs", "occurrences": 1, "agent_letter": "f",
             "decided_by": "the M2 agent: brand required, no equivalent"},
            {"brand": "Bendix", "occurrences": 2,
             "decided_by": "rules: Wikidata confirms the brand"}]
    merged = m2s.merge_spellings(rows)
    check("one brand written two ways -> one finding, plainest name kept",
          [r["brand"] for r in merged] == ["Formlabs", "Bendix"]
          and merged[0]["also_written"] == ["FormLabs Form"]
          and merged[0]["occurrences"] == 2)
    check("a merged spelling keeps its own place and words",
          any("l.2642" in x and "FormLabs Form" in x
              for x in merged[0]["locations"]))
    dfs = m2s.merge_spellings([{"brand": "Formlabs"}, {"brand": "DFS FormLabs"}])
    check("a name with a word before it joins its brand",
          [r["brand"] for r in dfs] == ["Formlabs"]
          and dfs[0]["also_written"] == ["DFS FormLabs"])
    ge = m2s.merge_spellings([{"brand": "General Electric"},
                              {"brand": "General Motors"}])
    check("two companies sharing a first word stay two findings",
          [r["brand"] for r in ge] == ["General Electric", "General Motors"])
    names = m2s.names_checked({"findings": merged, "ok": [],
                               "unresolved": [], "dropped": [
                                   {"brand": "RFSA", "decided_by":
                                    "rule: the tender's own acronym"}]})
    check("every name says who settled it, merged spellings included",
          [(n["name"], n["result"]) for n in names] == [
              ("Formlabs", "finding"), ("FormLabs Form", "finding"),
              ("Bendix", "finding"), ("RFSA", "dropped")]
          and all(n["decided_by"] for n in names))

    # ---- M2: the local model's letters settle the names the rules left open
    from tools import local_llm
    rows = [{"id": i, "brand": b, "document": "d.txt", "line_no": 1,
             "evidence": b} for i, b in enumerate(
                 ["Suite", "Conviron", "Axis", "Ford", "Mystery"], 1)]
    real_ask, real_text = local_llm.ask_json, m2s.m2_agent.TenderText
    local_llm.ask_json = lambda *a, **k: {"verdicts": [
        {"id": 1, "letter": "a"}, {"id": 2, "letter": "c"},
        {"id": 3, "letter": "f"}, {"id": 4, "letter": "unsure"},
        {"id": 9, "letter": "f"}]}
    m2s.m2_agent.TenderText = lambda ref: type(
        "T", (), {"docs": {"d.txt": ["x"]}, "owned": lambda self: "",
                  "_tag": lambda self, d, i: ""})()
    try:
        l1 = m2s.local_pass("ref", {"ok": [], "findings": [],
                                    "unresolved": rows, "dropped": []}, "", [])
    finally:
        local_llm.ask_json, m2s.m2_agent.TenderText = real_ask, real_text
    check("local model: a drops, c clears, f finds, the rest stays open",
          [r["brand"] for r in l1["dropped"]] == ["Suite"]
          and [r["brand"] for r in l1["ok"]] == ["Conviron"]
          and [r["brand"] for r in l1["findings"]] == ["Axis"]
          and [r["brand"] for r in l1["unresolved"]] == ["Ford", "Mystery"]
          and all(r["decided_by"] for r in l1["ok"] + l1["findings"]
                  + l1["unresolved"] + l1["dropped"]))

    # ---- M2: the local model says what each equivalence line covers
    from tools.documents import DOCLING_MARK
    lines = [DOCLING_MARK, "# 1. SEATING",
             "Seats: Recaro model X400 or equivalent",
             "Mirror: Bostrom model B200", "# 2. PUMPS", "[table]",
             "Flygt CS222", "Grundfos CR32", "Or equivalent for every item",
             "[end of table]", "# 3. LIGHTS", "Lights: Whelen L1 or better",
             "Beacon: Federal Signal F9", "# 4. GENERAL",
             "Brand names are for reference only",
             "No equivalent will be accepted"]
    at = {"Recaro": 3, "Bostrom": 4, "Flygt": 7, "Grundfos": 8,
          "Whelen": 12, "Federal": 13}
    rows = [{"id": i, "brand": b, "at": [("d.txt", n)]}
            for i, (b, n) in enumerate(at.items(), 1)]
    m2s.m2_agent.TenderText = lambda ref: type(
        "T", (), {"docs": {"d.txt": lines},
                  "bidder": {"d.txt": [False] * len(lines)}})()

    def scope(answers):
        """scope_pass with the local model's answers given."""
        local_llm.ask_json = lambda *a, **k: {"phrases": answers}
        try:
            trace = []
            l1 = m2s.scope_pass("ref", {"ok": [], "unresolved": rows}, trace)
        finally:
            local_llm.ask_json = real_ask
        return ({r["brand"]: r["status"] for r in l1["ok"]},
                [r["brand"] for r in l1["unresolved"]], trace)

    ok, open_, trace = scope([
        {"id": 1, "scope": "lines", "lines": [3], "quote": "or equivalent"},
        {"id": 2, "scope": "table", "quote": "Or equivalent for every item"},
        {"id": 3, "scope": "lines", "lines": [12], "quote": "or better"},
        {"id": 4, "scope": "tender",
         "quote": "No equivalent will be accepted"}])
    check("equivalence lines: lines and a marked table clear the names they "
          "cover; a quote that refuses is refused",
          ok == {"Recaro": "OK_EQUIV_LINES", "Flygt": "OK_EQUIV_TABLE",
                 "Grundfos": "OK_EQUIV_TABLE", "Whelen": "OK_EQUIV_LINES"}
          and open_ == ["Bostrom", "Federal"]
          and "1 answer(s) refused" in trace[0])
    ok, open_, trace = scope([
        {"id": 1, "scope": "tender", "quote": "or equivalent"},
        {"id": 3, "scope": "section", "quote": "or better"},
        {"id": 4, "scope": "tender", "quote": "for reference only"}])
    check("equivalence lines: 'whole tender' said of an item's line, or of "
          "words about no product, is refused; no section scope",
          ok == {} and len(open_) == 6 and "2 answer(s) refused" in trace[0])
    ok, open_, trace = scope([
        {"id": 4, "scope": "tender",
         "quote": "Brand names are for reference only"}])
    check("equivalence lines: a general statement on brands clears every "
          "name", len(ok) == 6 and set(ok.values()) == {"OK_EQUIV_TENDER"})
    lines[14] = ("Substitutes and alternatives that are equivalent in "
                 "product or a standard will be considered")
    ok, open_, trace = scope([
        {"id": 4, "scope": "tender", "quote": lines[14]}])
    check("equivalence lines: the definition of equivalent standards never "
          "clears the whole tender", ok == {} and len(open_) == 6)
    m2s.m2_agent.TenderText = real_text

    print(f"\n{FAILS} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
