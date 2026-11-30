"""
M3 AGENT - which other spellings in the award file are the SAME company as
a tender's winner ("AGILENT TECHNOLOGIES" / "AGILENT TECHNOLOGIES CANADA")?
Different companies also share an address, so the agent looks and decides.

    TOOLS  variants {"name"}  other spellings: same postal code or first word
           decide   {"same", "different", "reason"}, finish

Kept in code: only names the tools showed can be decided; "same" needs a
postal code shared with the winner, or the same name once generic words are
dropped; a joint venture is never one of its partners. Every decision is
stored (knowledge/supplier_spellings.csv) and never asked again; the
auditor's row wins.
"""


import csv
import io
import os
import re
import time

from agents import agent_loop
from tools import paths

# where every spelling decision is stored
ALIASES = paths.SUPPLIER_SPELLINGS
# its columns
ALIAS_COLS = ["winner", "name", "verdict", "reason", "decided_by", "date"]
# model calls per winner at most
MAX_STEPS = 6
# spellings offered per winner, closest first
MAX_CANDIDATES = 12

# words dropped before comparing names: they say where or what kind, not which
# company
GENERIC = {"CANADA", "CANADIAN", "GROUP", "THE", "LE", "LA", "LES", "DE",
           "DU", "DES", "ET", "AND", "OF", "LLP", "LP", "INTERNATIONAL",
           "DIVISION", "DIV", "HOLDINGS"}
# a joint venture: never the same company as one of its partners
RE_JV = re.compile(r"\b(JOINT VENTURE|J V|JV|S E N C|SENC|COENTREPRISE)\b")


def core(name):
    """A name without its generic words."""
    return " ".join(w for w in name.split() if w not in GENERIC)


# what describe() adds after a name, removed when the model copies it
RE_DESCRIPTION = re.compile(
    r"\s+-\s+[^()]*\([^()]*\)(?:;\s*\d+\s+AWARD\(S\))?\s*$", re.I)


def clean_name(text):
    """A name as the model wrote it, without the description we added."""
    return RE_DESCRIPTION.sub("", str(text or "").strip().upper()).strip()


def first_word(name):
    """The name's first meaningful word."""
    words = [w for w in core(name).split() if len(w) >= 4 and not w.isdigit()]
    return words[0] if words else ""


class AwardIndex:
    """The award file, looked up by name, postal code and first word."""

    def __init__(self, graph):
        """Index the suppliers by their first word."""
        self.g = graph
        self._by_first = {}
        for sup in graph["by_sup"]:
            w = first_word(sup)
            if w:
                self._by_first.setdefault(w, set()).add(sup)

    def codes(self, name):
        """A supplier's postal codes."""
        return set(self.g["postal"].get(name, ()))

    def describe(self, name):
        """A name with its city, postal codes and number of awards."""
        g = self.g
        cities = ", ".join(c for c, _ in g["city"].get(name, {}).most_common(2))
        codes = ", ".join(sorted(self.codes(name))) or "no postal code"
        return (f"{name} - {cities or 'city unknown'} ({codes}); "
                f"{len(g['by_sup'].get(name, []))} award(s)")

    def variants(self, name):
        """Other names at one of its postal codes, or with its first word."""
        out = set()
        for pc in self.codes(name):
            out |= self.g["at_postal"].get(pc, set())
        w = first_word(name)
        if w:
            out |= self._by_first.get(w, set())
        out.discard(name)
        shared = self.codes(name)
        return sorted(out, key=lambda n: (not (self.codes(n) & shared),
                                          first_word(n) != w, n)
                      )[:MAX_CANDIDATES]


def allowed_same(index, winner, name, accepted):
    """Code's rule for 'same company': None if allowed, else why not."""
    if RE_JV.search(name) and not RE_JV.search(winner):
        return "a joint venture is not the same company as a partner"
    if core(name) == core(winner):
        return None
    if index.codes(name) & index.codes(winner):
        return None
    return ("no shared postal code with the winner, and the names differ "
            "beyond generic words")


def group_of(winner, stored):
    """Every spelling already judged the same company as the winner."""
    links = {}
    for (w, n), r in stored.items():
        if r["verdict"] == "same":
            links.setdefault(w, set()).add(n)
            links.setdefault(n, set()).add(w)
    group, todo = {winner}, [winner]
    while todo:
        for n in links.get(todo.pop(), ()):
            if n not in group:
                group.add(n)
                todo.append(n)
    return group


def load_aliases(path=None):
    """The stored decisions, {(winner, name): row}; the auditor's row wins."""
    path = path or ALIASES
    out = {}
    if not os.path.exists(path):
        return out
    with io.open(path, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            key = (r["winner"], r["name"])
            if key in out and out[key]["decided_by"] == "auditor" \
                    and r["decided_by"] != "auditor":
                continue
            out[key] = r
    return out


def save_aliases(rows, path=None):
    """Add decisions to the stored ones."""
    path = path or ALIASES
    new = not os.path.exists(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with io.open(path, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=ALIAS_COLS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow(r)


# the agent's instructions
SYSTEM = """You check Canadian government award notices. The same supplier
is often written several ways, and different companies often share an
address. For the WINNER below, decide for each candidate spelling whether it
is the same company.

Same company: legal-form or language variants ("Groupe Bell Horizon" /
"Le Groupe Bell Horizon"), "Canada" added, a typo, an "operating as" name,
a renamed company at the same address doing the same kind of work.
Different: another business at the same address (an office tower, a
plaza), a numbered company you cannot tie to the winner, a joint venture
(never the same as one of its partners), a dealer of the winner's products.
When unsure, say different: a wrong merge invents a pattern.

Reply with ONE JSON object and nothing else:
{"thought": "<one sentence>", "action": "<tool>", "args": {...}}

Tools:
variants  {"name": "..."}   other spellings near this name
decide    {"same": ["..."], "different": ["..."], "reason": "<one sentence>"}
          names exactly as shown; obvious ones in your first reply
finish    {}                stop; undecided names stay apart
"""

# the last call: decide now, no tools
FINAL_SYSTEM = SYSTEM.split("Reply with ONE JSON")[0] + """\
You have finished looking. Decide now from what is shown.

Reply with ONE JSON object and nothing else:
{"same": ["..."], "different": ["..."], "reason": "<one sentence>"}
"""


def _tools():
    """The tools as sent to the model."""
    from tools import llm
    t = llm.tool
    names = {"type": "array", "items": {"type": "string"}}
    return [
        t("variants", "Other spellings near a name: same postal code, or "
                      "the same first word.",
          {"name": {"type": "string"}}, ["name"]),
        t("decide", "Same company as the winner or not, names exactly as "
                    "shown, with a one-sentence reason.",
          {"same": names, "different": names,
           "reason": {"type": "string"}}, ["reason"]),
        t("finish", "Stop; undecided names stay apart."),
    ]


def render(state, index):
    """The prompt: the winner, the names left, what was decided and done."""
    left = MAX_STEPS - state["steps"]
    out = [f"WINNER: {index.describe(state['winner'])}",
           f"Steps left: {left}.", "", "Candidates not decided yet:"]
    out += [f"  {index.describe(n)}" for n in state["open_names"]]
    if state["same"]:
        out += ["", "Decided same: " + "; ".join(state["same"])]
    if state["different"]:
        out += ["Decided different: " + "; ".join(state["different"])]
    out += agent_loop.history_text(state, "What you did so far:", 160, 1200)
    return "\n".join(out)


def tools_for(index, winner, shown, accepted):
    """What each tool does, for one winner."""
    def variants(state, args):
        """Tool: other spellings near a name."""
        name = clean_name(args.get("name"))
        found = index.variants(name)
        shown.update(found)
        return "\n".join(index.describe(n) for n in found) or \
            f"no other spelling near '{name}'"

    def decide(state, args):
        """Tool: keep the model's same/different decisions that pass the
        checks."""
        same, different = list(state["same"]), list(state["different"])
        open_names, reasons = list(state["open_names"]), dict(state["reasons"])
        notes = []
        reason = str(args.get("reason", ""))[:300]
        for verdict, names in (("same", args.get("same")),
                               ("different", args.get("different"))):
            for n in names if isinstance(names, list) else []:
                n = clean_name(n)
                if n not in shown:
                    notes.append(f"'{n}': refused - not a name the tools "
                                 f"showed; copy the name only, without "
                                 f"' - city (codes)'")
                    continue
                if n in same or n in different:
                    continue
                if verdict == "same":
                    why = allowed_same(index, winner, n,
                                       list(accepted) + same)
                    if why:
                        notes.append(f"'{n}': refused as same - {why}")
                        continue
                    same.append(n)
                else:
                    different.append(n)
                reasons[n] = reason
                if n in open_names:
                    open_names.remove(n)
                notes.append(f"'{n}': {verdict}")
        return ("\n".join(notes) or "error: give 'same' and/or 'different'",
                {"same": same, "different": different,
                 "open_names": open_names, "reasons": reasons})

    return {"variants": variants, "decide": decide}


# the agent, as the engine runs it
SPEC = agent_loop.Spec(
    tag="m3_agent", system=SYSTEM, final_system=FINAL_SYSTEM, tools=_tools,
    final_action="decide", final_keys=("same", "different"),
    max_steps=MAX_STEPS, all_done="every candidate decided")


def aliases_for(winner, graph, ask=None, use_graph=True, path=None,
                store=True, only=None):
    """Spellings of a winner that are the same company: stored ones, then the
    agent."""
    if "_m3_index" not in graph:
        graph["_m3_index"] = AwardIndex(graph)
    index = graph["_m3_index"]
    stored = load_aliases(path)
    cands = [n for n in index.variants(winner) if only is None or only(n)]
    members = group_of(winner, stored)
    known = {}
    for n in cands:
        if n in members:
            known[n] = {"verdict": "same"}
        else:
            row = next((stored[(m, n)] for m in members
                        if (m, n) in stored), None)
            if row:
                known[n] = row
    same = [n for n, r in known.items() if r["verdict"] == "same"]
    different = [n for n, r in known.items() if r["verdict"] == "different"]
    todo = [n for n in cands if n not in known]
    trace = [f"{len(cands)} candidate spelling(s), {len(known)} already "
             f"decided, {len(todo)} to ask"]
    out = {"same": same, "different": different, "asked": todo, "steps": 0,
           "stop_reason": "nothing to ask" if not todo else "",
           "engine": "none", "trace": trace}
    if not todo:
        return out

    state = {"winner": winner, "open_names": todo, "same": [],
             "different": [], "reasons": {}}
    state, engine, steps, models = agent_loop.run_agent(
        SPEC, state, lambda s: render(s, index),
        tools_for(index, winner, set(cands), same),
        is_open=lambda s: bool(s["open_names"]), ask=ask,
        use_graph=use_graph)

    today = time.strftime("%Y-%m-%d")
    rows = [{"winner": winner, "name": n, "verdict": v,
             "reason": state["reasons"].get(n, ""), "decided_by": "agent",
             "date": today}
            for v in ("same", "different") for n in state[v]]
    if store and rows:
        save_aliases(rows, path)
    out.update(same=same + state["same"],
               different=different + state["different"],
               steps=state["steps"], stop_reason=state["stop_reason"],
               engine=engine, models=models, trace=trace + steps)
    return out
