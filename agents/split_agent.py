"""
SPLIT-PURCHASE AGENT - one need cut into several contracts, so that each
stays under the $25,000 limit for buying goods without competition
(Government Contracts Regulations, s. 6(b)(i)). Award file only.

    1. the rule      find_groups: same buyer and supplier, non-competitive
                     goods contracts of $25,000 or less, within 30 days,
                     together over $25,000 - the candidates
    2. the agent     investigates each candidate with its tools (history,
                     detail) and decides: split / separate / unclear
    3. the check     a "split" must quote words found in two or more of the
                     group's titles, and rare in this pair's other contracts;
                     a split never backed that way ends as "unclear"
    4. saving        each verdict is stored and never asked again; the
                     auditor's verdict decides. A split is a watch, never an
                     alert: the award file cannot show intent.

    python tenderlens.py splits [--agent]       (eval splits: against labels)
"""

import argparse
import collections
import csv
import io
import json
import os
import re
import sys
import time
from datetime import date

from agents import agent_loop
from tools import names, paths
from tools.awards import AWARDS, key, load_records

LIMIT = 25_000          # dollars, goods without competition
WINDOW_DAYS = 30
NEAR = 0.95             # 95% of the limit or more: "just under"
SPECIFIC = 0.10         # a quote in 10% of the pair's other contracts or
                        # more describes their usual trade, not one need
MAX_STEPS = 5
HISTORY_SHOWN = 15
VERDICTS_ALLOWED = ("split", "separate", "unclear")
VERDICT_COLS = ["group", "verdict", "reason", "quote", "decided_by", "date"]


# ------------------------------------------------------------- 1. the rule
def sole_source_goods(r):
    return (r["cat"].replace("*", "").strip() == "GD"
            and r["method"].lower().startswith("non-competitive"))


def find_groups(records, families=None):
    """The candidate groups (see the top)."""
    pairs = collections.defaultdict(list)
    for r in records:
        if (r["date"] and sole_source_goods(r) and 0 < r["value"] <= LIMIT
                and r["supplier_key"] and (not families or any(
                    u[:4] in families
                    for u in re.findall(r"\d{8}", r["unspsc"])))):
            pairs[(r["buyer_key"], r["supplier_key"])].append(r)
    groups = []
    for _pair, recs in sorted(pairs.items()):
        recs.sort(key=lambda r: r["date"])
        while recs:                     # the first contract and the ones
            start = date.fromisoformat(recs[0]["date"])     # within 30 days
            part = [r for r in recs if (date.fromisoformat(r["date"])
                                        - start).days <= WINDOW_DAYS]
            if len(part) > 1 and sum(r["value"] for r in part) > LIMIT:
                groups.append(make_group(part))
            recs = recs[len(part):]
    return groups


RE_CODE = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])"
                     r"[A-Z0-9]+(?:-[A-Z0-9]+)+\b")


def codes(text):
    """Reference codes in a title: letters and digits joined by hyphens
    ('EP916-240077')."""
    return set(RE_CODE.findall(text or ""))


def make_group(recs):
    """A group, with the facts code computes for the agent."""
    r0, total = recs[0], sum(r["value"] for r in recs)
    shared = collections.Counter(c for r in recs for c in codes(r["title"]))
    return {"id": f"{r0['date']}|{r0['buyer_key'][:40]}|"
                  f"{r0['supplier_key'][:40]}",
            "buyer": r0["buyer"], "supplier": r0["supplier"],
            "buyer_key": r0["buyer_key"], "supplier_key": r0["supplier_key"],
            "records": recs, "total": round(total, 2),
            "days": (date.fromisoformat(recs[-1]["date"])
                     - date.fromisoformat(r0["date"])).days,
            "same_day": len({r["date"] for r in recs}) < len(recs),
            "near_limit": [r["id"] for r in recs
                           if r["value"] >= NEAR * LIMIT],
            "shared_codes": sorted(c for c, n in shared.items() if n > 1)}


def rule_verdict(g):
    """The rules' own answer, used when no model answers: a reference code
    in two titles, or two contracts on one day -> split."""
    return "split" if (g["shared_codes"] or g["same_day"]) else "separate"


# ------------------------------------------------------ 2. the agent's tools
def line(r, desc=True):
    out = (f"{r['date']} | ${r['value']:,.0f} | {r['method'][:28]} | "
           f"{r['id']} | {r['title'][:90]}")
    if desc and r["desc"] and key(r["desc"]) != key(r["title"]):
        out += f" | {r['desc'][:150]}"
    return out


class Index:
    """The award records, looked up by buyer and supplier, or by contract."""
    def __init__(self, records):
        self.by_pair = collections.defaultdict(list)
        self.by_id = {}
        for r in records:
            self.by_pair[(r["buyer_key"], r["supplier_key"])].append(r)
            self.by_id[r["id"]] = r

    def history(self, g):
        """Tool: every contract from this buyer to this supplier."""
        recs = sorted(self.by_pair[(g["buyer_key"], g["supplier_key"])],
                      key=lambda r: r["date"], reverse=True)
        methods = collections.Counter(r["method"][:28] or "?" for r in recs)
        out = [f"{len(recs)} award(s) from this buyer to this supplier: "
               + ", ".join(f"{m} {n}" for m, n in methods.most_common())]
        out += [line(r, desc=False) for r in recs[:HISTORY_SHOWN]]
        if len(recs) > HISTORY_SHOWN:
            out.append(f"... {len(recs) - HISTORY_SHOWN} more")
        return "\n".join(out)

    def detail(self, contract):
        """Tool: one contract in full."""
        r = self.by_id.get(str(contract or "").strip())
        if r is None:
            return f"no award '{contract}' (use an id shown in a line)"
        return "\n".join(f"{k}: {r[k]}" for k in (
            "id", "ref", "date", "method", "title", "desc", "end_user",
            "region", "start", "end") if r[k]) + f"\nvalue: ${r['value']:,.2f}"


# ------------------------------------------------------------- 3. the check
def quote_holds(g, quote, index):
    """None if the quote can back a split, else why not."""
    if len(names.words(quote)) < 2 and not codes(quote):
        return "quote two or more words, or a reference code"
    says = lambda r: names.says(r["title"] + " \n " + r["desc"], quote)
    if sum(map(says, g["records"])) < 2:
        return ("the quote is not in two or more of the group's titles or "
                "descriptions")
    inside = {r["id"] for r in g["records"]}
    others = [r for r in index.by_pair[(g["buyer_key"], g["supplier_key"])]
              if r["id"] not in inside]
    common = sum(map(says, others))
    if others and common / len(others) >= SPECIFIC:
        return (f"the quote is in {common} of this buyer and supplier's "
                f"{len(others)} other contracts: it describes what they "
                f"usually trade, not one need")
    return None


# -------------------------------------------------------------- the agent
SYSTEM = f"""You help a government auditor in Canada. A goods contract may
be given to a supplier without competition only if it is ${LIMIT:,} or
less. Cutting ONE need into several contracts so that each stays under that
limit avoids the competition the rule requires.

Below is a GROUP: one buyer gave one supplier several non-competitive goods
contracts, each under the limit, within {WINDOW_DAYS} days, together over it.
Decide whether it is:
  split     ONE need cut into pieces: the same project, order or reference
            code, the same items for the same place, pieces bought on the
            same day, values placed just under the limit.
  separate  different needs that happen to be close in time: different
            items, different end users or places, a supplier this buyer
            uses for routine small orders all year.
  unclear   the records cannot tell.
A wrong "split" accuses a buyer; when the records do not show one need, say
separate or unclear. Values and dates are computed for you; never compute.

Reply with ONE JSON object and nothing else:
{{"thought": "<one sentence>", "action": "<tool>", "args": {{...}}}}

Tools:
history  {{}}                    every award from this buyer to this supplier
detail   {{"contract": "<id>"}}  one award in full (end user, place, dates)
decide   {{"verdict": "split|separate|unclear", "reason": "<one sentence>",
          "quote": "<for split: words that appear in two or more of the
                    group's titles or descriptions and show it is one need>"}}
finish   {{}}                    stop without a verdict
"""

FINAL_SYSTEM = SYSTEM.split("Reply with ONE JSON")[0] + """\
You have finished looking. Decide now from what is shown.

Reply with ONE JSON object and nothing else:
{"verdict": "split|separate|unclear", "reason": "<one sentence>",
 "quote": "<for split: words found in two or more of the group's titles>"}
"""


def _tools():
    from tools import llm
    t = llm.tool
    return [
        t("history", "Every award from this buyer to this supplier."),
        t("detail", "One award in full.",
          {"contract": {"type": "string"}}, ["contract"]),
        t("decide", "The verdict, a one-sentence reason, and for split the "
                    "words that appear in two or more of the group's titles.",
          {"verdict": {"type": "string", "enum": list(VERDICTS_ALLOWED)},
           "reason": {"type": "string"}, "quote": {"type": "string"}},
          ["verdict", "reason"]),
        t("finish", "Stop without a verdict."),
    ]


SPEC = agent_loop.Spec(
    tag="split_agent", system=SYSTEM, final_system=FINAL_SYSTEM,
    tools=_tools, final_action="decide", final_keys=("verdict",),
    max_steps=MAX_STEPS, trace_widths=(160, 300))


def render_group(g):
    """The group as the agent (and the labeller) sees it."""
    out = [f"BUYER: {g['buyer']}", f"SUPPLIER: {g['supplier']}",
           f"{len(g['records'])} contracts in {g['days']} day(s), together "
           f"${g['total']:,.0f} (limit ${LIMIT:,} each):"]
    out += ["  " + line(r) for r in g["records"]]
    facts = (["two or more were awarded on the same day"] * g["same_day"]
             + [f"{len(g['near_limit'])} at {NEAR:.0%} of the limit or more"]
             * bool(g["near_limit"])
             + ["reference code in two titles: "
                + ", ".join(g["shared_codes"])] * bool(g["shared_codes"]))
    if facts:
        out.append("Computed: " + "; ".join(facts) + ".")
    return "\n".join(out)


def judge(g, index, ask=None, use_graph=True):
    """The agent on one group -> {"verdict" ("" if none), "reason", "quote",
    "steps", "stop_reason", "engine", "trace", "models"}."""
    def decide(state, args):
        v = str(args.get("verdict", "")).strip().lower()
        quote = str(args.get("quote", ""))[:200]
        if v not in VERDICTS_ALLOWED:
            return "refused: verdict must be split, separate or unclear"
        why = quote_holds(g, quote, index) if v == "split" else None
        if why:
            return (f"refused: {why}. For split, quote words specific to "
                    f"these contracts (a reference code, the same items for "
                    f"the same place); otherwise say separate or unclear")
        return (f"verdict: {v}", {"verdict": v,
                                  "reason": str(args.get("reason", ""))[:300],
                                  "quote": quote if v == "split" else ""},
                "verdict given")

    tools = {"history": lambda s, a: index.history(g),
             "detail": lambda s, a: index.detail(a.get("contract")),
             "decide": decide}
    render = lambda s: "\n".join(
        [render_group(g), "", f"Steps left: {MAX_STEPS - s['steps']}."]
        + agent_loop.history_text(s, arg_width=160, obs_width=1500))
    state, engine, trace, models = agent_loop.run_agent(
        SPEC, {"verdict": "", "reason": "", "quote": ""}, render, tools,
        ask=ask, use_graph=use_graph)
    if not state["verdict"] and any(
            h["observation"].startswith("refused:")
            and str(h["args"].get("verdict", "")).lower() == "split"
            for h in state["history"]):
        # the agent wanted a split it could never back with a quote
        state = {**state, "verdict": "unclear",
                 "reason": "The agent saw a possible split but could not "
                           "quote words specific to these contracts.",
                 "stop_reason": "split without a specific quote: unclear"}
        trace.append("code: a split never backed by a specific quote is "
                     "unclear")
    return {"verdict": state["verdict"], "reason": state["reason"],
            "quote": state["quote"], "steps": state["steps"],
            "stop_reason": state["stop_reason"], "engine": engine,
            "trace": trace, "models": models}


# ------------------------------------------------------------- 4. saving
def by_who(path=None):
    """{group id: {"agent": row, "auditor": row}} - the newest of each."""
    path = path or paths.SPLIT_VERDICTS
    out = collections.defaultdict(dict)
    if os.path.exists(path):
        with io.open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                who = "auditor" if r["decided_by"] == "auditor" else "agent"
                out[r["group"]][who] = r
    return out


def save_verdict(row, path=None):
    path = path or paths.SPLIT_VERDICTS
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=VERDICT_COLS)
        if new:
            w.writeheader()
        w.writerow(row)


def route(verdict):
    """split -> watch, never alert: the award file cannot show intent."""
    return "watch" if verdict == "split" else "close"


# ------------------------------------------------------------------ a run
def run(families=None, agent=False, redo=False):
    """Find the groups; with `agent`, judge those not judged yet (`redo`:
    all, the auditor's verdicts kept); save the run for the page.
    Returns (rows, the run's folder)."""
    records = load_records(AWARDS)
    index = Index(records)
    stored = by_who()
    rows = []
    for g in find_groups(records, families):
        st = stored.get(g["id"], {}).get("agent")
        aud = stored.get(g["id"], {}).get("auditor")
        res = judge(g, index) if agent and (redo or not st) else {}
        if res.get("verdict"):
            st = {"group": g["id"], "verdict": res["verdict"],
                  "reason": res["reason"], "quote": res["quote"],
                  "decided_by": "agent", "date": time.strftime("%Y-%m-%d")}
            save_verdict(st)
        st, aud = st or {}, aud or {}
        rows.append({"group": g["id"], "buyer": g["buyer"],
                     "supplier": g["supplier"], "n": len(g["records"]),
                     "total": g["total"], "days": g["days"],
                     "rule": rule_verdict(g), "agent": st.get("verdict", ""),
                     "reason": st.get("reason", ""),
                     "quote": st.get("quote", ""),
                     "auditor": aud.get("verdict", ""),
                     "route": route(aud.get("verdict")
                                    or st.get("verdict", "")),
                     "lines": [line(r) for r in g["records"]],
                     "group_text": render_group(g),
                     "stop": res.get("stop_reason", ""),
                     "trace": res.get("trace", [])})
    out_dir = os.path.join(paths.SPLIT_RUNS, time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out_dir, exist_ok=True)
    with io.open(os.path.join(out_dir, "groups.json"), "w",
                 encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    return rows, out_dir


def summary(rows):
    """One line per group: rule, agent, route, total, supplier, buyer."""
    return "\n".join(
        f"{r['rule']:9s} {r['agent'] or '-':9s} {r['route']:6s}"
        f" ${r['total']:>9,.0f} {r['n']}x {r['days']:>2}d  "
        f"{r['supplier'][:30]:30s} {r['buyer'][:40]}"
        + (f"\n{'':27s}{r['reason'][:150]}" if r["reason"] else "")
        + (f"\n{'':27s}no verdict: {r['stop'][:120]}"
           if r["stop"] and not r["agent"] else "") for r in rows)


def main():
    ap = argparse.ArgumentParser(description="split purchases")
    ap.add_argument("--families", default="",
                    help="comma-separated UNSPSC-4 families (default: all)")
    ap.add_argument("--agent", action="store_true",
                    help="the agent judges the groups not judged yet")
    ap.add_argument("--redo", action="store_true",
                    help="with --agent: ask again on every group")
    a = ap.parse_args()
    fams = {f.strip() for f in a.families.split(",") if f.strip()} or None
    rows, out_dir = run(fams, a.agent, a.redo)
    text = summary(rows)
    print(text)
    with io.open(os.path.join(out_dir, "summary.txt"), "w",
                 encoding="utf-8") as f:
        f.write(text + "\n")
    waiting = sum(1 for r in rows if not r["auditor"]
                  and "split" in (r["agent"] or r["rule"], r["rule"]))
    no_model = sum(1 for r in rows if r["stop"].startswith(
        "model unavailable") and not r["agent"])
    print(f"\n@@ splits {len(rows)} {waiting} {no_model}")   # for the update
    print(f"-> {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
