"""
M4's checks (agents/m4_checks.py), with a fake award look-up - no text, no
award file, no network, no tokens. Checks what must hold: the check runs
only when there is a brand finding and a winner, and the winner's other
awards (with the spellings M3 accepted) are shown but never counted.

    python -m tests.test_m4_checks
"""


import copy
import sys

from agents import m4_case_builder as m4
from agents import m4_checks

FAILS = 0
DOC = "01_rfp.pdf"
M1 = {"reference": "t-1", "signals": []}


def finding(brand, line, text, letter=None):
    return {"level": 1, "kind": "brand_without_equivalent", "brand": brand,
            "confidence": "medium", "claim": f"Names '{brand}'",
            "source": {"file": DOC, "where": f"page 1, line {line}",
                       "line": text, "context": None, "checked": True},
            "line_no": line, "agent_letter": letter}


def m2(*findings):
    return {"reference": "t-1", "readable": True,
            "level1": {"findings": len(findings), "ok": 0, "unresolved": 0},
            "findings": list(findings), "trace": []}


HONDA = finding("Honda", 2, "The engine must be a Honda GX390.")
NET = finding("Net", 3, "Payment terms: Net 30 days.")
M3 = {"reference": "t-1", "available": True, "agent": False, "findings": [],
      "trace": [], "award": {"supplier": "ACME POWER INC",
                             "supplier_key": "ACME POWER",
                             "other_spellings": [], "spelling_keys": []}}
M3_SPELT = copy.deepcopy(M3)
M3_SPELT["agent"] = True
M3_SPELT["award"].update(other_spellings=["HONDA POWER EQUIPMENT CANADA"],
                         spelling_keys=["HONDA POWER EQUIPMENT"])


def check(name, ok):
    global FAILS
    print(("ok   " if ok else "FAIL ") + name)
    FAILS += 0 if ok else 1


def finder():
    """A fake award look-up, logged in order."""
    log = []

    def find(text, keys):
        log.append((text, tuple(keys)))
        return {"count": 1, "lines": ["2025-01-01 | DND | Honda pumps"]}
    find.log = log
    return find


def run(m2_, m3_=M3, find=None):
    return m4_checks.check_case("t-1", M1, copy.deepcopy(m2_),
                                copy.deepcopy(m3_), find or finder())


def main():
    before = m4.build_case(M1, m2(HONDA, NET), M3)
    check("the case starts as an alert (two rule findings)",
          before["route"] == "alert")
    check("build_case without checks writes no 'Checked again' section",
          "Checked again" not in before["narrative"]
          and before["followups"] == [])
    lettered = finding("Honda", 2, "The engine must be a Honda GX390.", "f")

    # ---- when nothing runs
    f = finder()
    case = run(m2(), find=f)
    check("no brand finding: no check runs",
          not f.log and case["m4_checks"]["note"] == "no brand finding")
    f = finder()
    case = run(m2(lettered), dict(M3, award=None), find=f)
    check("a brand finding but no winner: nothing runs",
          not f.log and case["m4_checks"]["note"] == "nothing to check")
    case = m4_checks.check_case("t-1", M1, m2(lettered), copy.deepcopy(M3),
                                None)
    check("no award file: nothing runs",
          case["m4_checks"]["note"] == "nothing to check")
    check("a finding is never sent back to the M2 agent (no re-read)",
          not hasattr(m4_checks, "_recheck"))
    check("the winner's spellings are left to the M3 agent (no second ask)",
          not hasattr(m4_checks, "_spellings"))

    # ---- winner's awards: information only
    f = finder()
    case = run(m2(lettered), find=f)
    base = m4.build_case(M1, m2(lettered), M3)
    check("winner's award titles are shown, never counted",
          case["claims"] == base["claims"] and case["route"] == base["route"]
          and "not counted" in case["narrative"]
          and case["m4_checks"]["checks"] == 1)
    check("every brand finding is searched in the winner's awards",
          [x[0] for x in f.log] == ["Honda"])
    f = finder()
    run(m2(lettered), M3_SPELT, find=f)
    check("the spellings M3 accepted are searched too",
          f.log == [("Honda", ("HONDA POWER EQUIPMENT",))])

    print(f"\n{FAILS} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
