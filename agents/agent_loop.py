"""
THE AGENT ENGINE - shared by the three agents (M2, M3, split purchases).

An agent is a Spec: its instructions, its tools, the tool that gives its
answer. The engine runs it: decide (the model picks ONE tool) -> act (the
tool runs; code checks the result) -> decide ... until the answer, "finish",
nothing left open, or the step budget. At the last step an agent with work
left gets one more call, with no tools, for its answer.

Kept in code for every agent: a reply that is not JSON costs one step; no
model stops the agent ("model unavailable: ..."); a repeated look-up is
answered "already done" once, then that tool is taken away (Spec.lookups).
The loop is a LangGraph graph; without langgraph, the same plain loop.
"""

import collections
import functools
import inspect
import json
from dataclasses import dataclass
from typing import TypedDict

# LangGraph runs the loop when installed; otherwise the plain loop does.
try:
    from langgraph.graph import END, StateGraph
except ImportError:
    StateGraph = None


@dataclass(frozen=True)
class Spec:
    """One agent: its instructions, its tools, the tool that gives its answer."""
    # the agent's name in the token log
    tag: str
    # its instructions
    system: str
    # the last call: decide now, no tools
    final_system: str
    # () -> the tools sent to the model, in menu order
    tools: object
    # the tool that gives the agent's answer
    final_action: str
    # a reply holding these keys is that answer
    final_keys: tuple
    # model calls at most
    max_steps: int
    # longest answer the model may write
    max_tokens: int = 2000
    # keep only these keys of a final reply (empty: all)
    keep_final: tuple = ()
    # tools whose repeated calls are refused
    lookups: tuple = ()
    # stop reason when nothing is left open
    all_done: str = ""
    # what the model is told when its reply is not JSON
    no_json: str = "error: reply with one JSON object with an 'action'"
    # characters of arguments and result kept in the trace
    trace_widths: tuple = (120, 400)


def run_agent(spec, state, render, tools, is_open=None, ask=None,
              use_graph=True, state_type=None):
    """Run one agent to the end: (final state, engine, trace lines, models
    used)."""
    state = dict(state, history=[], steps=0, done=False, stop_reason="")
    state_type = state_type or TypedDict(
        "AgentState", {k: type(v) for k, v in state.items()})
    models = collections.Counter()
    if ask is None:
        ask = default_asker(spec, models)
    is_open = is_open or (lambda s: True)
    decide = _decide(spec, render, ask, is_open)
    act = _act(spec, tools, is_open)
    state, engine = run(state, decide, act, state_type, spec.max_steps,
                        use_graph)
    wa, wo = spec.trace_widths
    trace = [f"step {h['step']}: {h['action']} "
             f"{json.dumps(h['args'], ensure_ascii=False)[:wa]} -> "
             f"{h['observation'].replace(chr(10), ' | ')[:wo]}"
             for h in state["history"]]
    return state, engine, trace, dict(models)


def default_asker(spec, models):
    """The Groq model, with the agent's tools on every call but the last."""
    from tools import llm
    call = llm.json_asker(models, strong=True, max_tokens=spec.max_tokens,
                          tag=spec.tag)

    def ask(system, user, drop=()):
        """One model call, without the tools taken away."""
        tools = None if system == spec.final_system else [
            t for t in spec.tools() if t["name"] not in drop]
        return call(system, user, tools=tools)
    return ask


def history_text(state, title="What you did so far:", arg_width=160,
                 obs_width=1500, last=None):
    """The steps so far, as the model sees them in its next prompt."""
    hist = state["history"][-last:] if last else state["history"]
    if not hist:
        return []
    out = ["", title]
    for h in hist:
        out.append(f"- step {h['step']}: {h['action']} "
                   f"{json.dumps(h['args'], ensure_ascii=False)[:arg_width]}")
        out.append("  -> " + h["observation"][:obs_width]
                   .replace("\n", "\n     "))
    return out


def blocked(history, lookups, repeats_allowed=1):
    """Tools taken away: a look-up the model repeated twice with the same
    arguments."""
    seen = collections.Counter(
        (h["action"], json.dumps(h["args"], sort_keys=True))
        for h in history if h["action"] in lookups)
    return sorted({a for (a, _), n in seen.items()
                   if n > repeats_allowed + 1})


def _decide(spec, render, ask, is_open):
    """The decide step: ask the model for one action."""
    def reply(state, final=False):
        """One model reply -> (action, args, thought)."""
        gone = blocked(state["history"], spec.lookups)
        call = (functools.partial(ask, drop=gone)
                if gone and "drop" in inspect.signature(ask).parameters
                else ask)
        r = ask_model(call, spec.final_system if final else spec.system,
                      render(state))
        if "action" not in r and any(k in r for k in spec.final_keys):
            args = ({k: r[k] for k in spec.keep_final if k in r}
                    if spec.keep_final else r)
            return spec.final_action, args, ""
        return parse_action(r)

    def decide(state):
        """Ask for the next action; at the last step, one more call for the
        answer."""
        try:
            action, args, thought = reply(state)
            if (state["steps"] + 1 >= spec.max_steps
                    and action != spec.final_action and is_open(state)):
                action, args, thought = reply(state, final=True)
        except Exception as e:
            return {"done": True,
                    "stop_reason": f"model unavailable: {str(e)[:200]}"}
        return {"history": state["history"] + [{
                    "step": state["steps"] + 1, "action": action,
                    "args": args, "thought": thought, "observation": ""}],
                "steps": state["steps"] + 1}
    return decide


def _act(spec, tools, is_open):
    """The act step: run the chosen tool and decide whether the agent stops."""
    names = [t["name"] for t in spec.tools()]

    def act(state):
        """Run the action, record what it gave, and say whether to stop."""
        h = dict(state["history"][-1])
        action, args = h["action"], h["args"]
        updates, reason = {}, None
        same = [p["step"] for p in state["history"][:-1]
                if action in spec.lookups and p["action"] == action
                and p["args"] == args]
        if action in blocked(state["history"][:-1], spec.lookups):
            obs = (f"error: '{action}' is no longer available - you repeated "
                   f"it. Use another tool or {spec.final_action}.")
        elif same:
            obs = (f"already done at step {same[0]} - same result as there. "
                   f"Do not repeat: {spec.final_action} with what you know.")
        elif action in tools:
            got = tools[action](state, args)
            got = got if isinstance(got, tuple) else (got,)
            obs = got[0]
            updates = got[1] if len(got) > 1 else {}
            reason = got[2] if len(got) > 2 else None
        elif action == "finish":
            obs, reason = "finished", "finished by the model"
        elif not action:
            obs = spec.no_json
        else:
            obs = (f"error: unknown action '{action}'. Use one of: "
                   f"{', '.join(names)}")
        h["observation"] = obs
        new = {**state, **updates}
        stop = bool(reason) or not is_open(new) or \
            state["steps"] >= spec.max_steps
        why = (reason or (spec.all_done if not is_open(new) else
                          "step budget used" if stop else ""))
        return {**updates, "history": state["history"][:-1] + [h],
                "done": stop, "stop_reason": why}
    return act


def run(state, decide, act, state_type, max_steps, use_graph=True):
    """Run decide -> act until done, with LangGraph or the plain loop."""
    if not (use_graph and StateGraph is not None):
        return run_loop(state, decide, act), "loop"
    g = StateGraph(state_type)
    g.add_node("decide", decide)
    g.add_node("act", act)
    g.set_entry_point("decide")
    g.add_conditional_edges("decide", lambda s: "end" if s["done"] else "act",
                            {"act": "act", "end": END})
    g.add_conditional_edges("act", lambda s: "end" if s["done"] else "decide",
                            {"decide": "decide", "end": END})
    final = g.compile().invoke(state, {"recursion_limit": 4 * max_steps + 4})
    return final, "langgraph"


def run_loop(state, decide, act):
    """The same loop without LangGraph."""
    while not state["done"]:
        state = {**state, **decide(state)}
        if state["done"]:
            break
        state = {**state, **act(state)}
    return state


def ask_model(ask, system, user):
    """One model call -> the reply as a dict ({} if not JSON); an outage is
    raised."""
    try:
        reply = ask(system, user)
    except ValueError:
        return {}
    except RuntimeError as e:
        if type(e).__name__ != "EmptyAnswer":
            raise
        return {}
    return reply if isinstance(reply, dict) else {}


def parse_action(reply):
    """A reply -> (action, args, thought), whatever shape the model used."""
    if "action" not in reply and "name" in reply:
        reply = {"action": reply.get("name"),
                 "args": reply.get("arguments") or {}}
    inner = reply.get("args")
    if (str(reply.get("action", "")).strip().lower() in ("json", "response")
            and isinstance(inner, dict) and "action" in inner):
        reply = inner
    action = str(reply.get("action", "")).strip().lower().split(".")[-1]
    args = reply.get("args") if isinstance(reply.get("args"), dict) else {}
    return action, args, str(reply.get("thought", ""))[:300]
