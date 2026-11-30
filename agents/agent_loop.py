"""
THE AGENT ENGINE - what the three agents (M2, M3, split purchases) share.

An agent is described by a Spec: its instructions, its tools, the action
that ends it, and a few words of its own. The engine runs it:

    decide  asks the model for ONE action: a tool and its arguments. At the
            last step, an agent that still has work gets one more call with
            no tools, asking only for its final answer.
    act     runs the tool the agent chose, and stops when the tool says so
            (a verdict, "finish"), when nothing is left open, or when the
            step budget is used.

    decide -> act -> decide -> ... -> done

Kept in code for every agent: a reply that is not JSON costs one step; no
model answering stops the agent ("model unavailable: ..."); an unknown tool
is explained back to the model. For the tools listed in Spec.lookups, a call
repeated with the same arguments is answered "already done" once, and a
second repeat takes that tool out of the agent's menu.

The loop is a LangGraph graph. Without langgraph installed, the same two
steps run in a plain while-loop - same result (the tests compare both).
"""

import collections
import functools
import inspect
import json
from dataclasses import dataclass
from typing import TypedDict

try:
    from langgraph.graph import END, StateGraph
except ImportError:
    StateGraph = None


@dataclass(frozen=True)
class Spec:
    tag: str                  # the agent's name in the token log
    system: str               # its instructions
    final_system: str         # the last call: decide now, no tools
    tools: object             # () -> tool schemas (llm.tool), in menu order
    final_action: str         # the tool that gives the agent's answer
    final_keys: tuple         # a reply holding these keys IS that answer
    max_steps: int
    max_tokens: int = 2000
    keep_final: tuple = ()    # keep only these keys of a final reply
    lookups: tuple = ()       # tools whose repeats are refused
    all_done: str = ""        # stop reason when nothing is left open
    no_json: str = "error: reply with one JSON object with an 'action'"
    trace_widths: tuple = (120, 400)   # arguments, result, in the trace


def run_agent(spec, state, render, tools, is_open=None, ask=None,
              use_graph=True, state_type=None):
    """Run one agent to the end.

    state: its starting fields; the engine adds history, steps, done and
    stop_reason. render(state) -> the prompt. tools: {name: f(state,
    args)} returning an observation, or (observation, state updates), or
    (observation, updates, stop reason). is_open(state): work left (None:
    always). ask: (system, user) -> dict; default: the Groq model.
    Returns (final state, "langgraph" | "loop", trace lines, models)."""
    state = dict(state, history=[], steps=0, done=False, stop_reason="")
    # LangGraph needs the state's fields declared: made from the state itself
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
    """The Groq model, with native tools on every call but the last (and
    without the tools taken away)."""
    from tools import llm
    call = llm.json_asker(models, strong=True, max_tokens=spec.max_tokens,
                          tag=spec.tag)

    def ask(system, user, drop=()):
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
    """Tools taken away: a look-up repeated with the same arguments more
    than `repeats_allowed` times. Measured 2026-11-29 (Axis camera, 2510):
    the M2 agent asked for the same line 5 times; told "already done", it
    went on."""
    seen = collections.Counter(
        (h["action"], json.dumps(h["args"], sort_keys=True))
        for h in history if h["action"] in lookups)
    return sorted({a for (a, _), n in seen.items()
                   if n > repeats_allowed + 1})


def _decide(spec, render, ask, is_open):
    def reply(state, final=False):
        gone = blocked(state["history"], spec.lookups)
        call = (functools.partial(ask, drop=gone)
                if gone and "drop" in inspect.signature(ask).parameters
                else ask)
        r = ask_model(call, spec.final_system if final else spec.system,
                      render(state))
        if "action" not in r and any(k in r for k in spec.final_keys):
            args = ({k: r[k] for k in spec.keep_final if k in r}
                    if spec.keep_final else r)
            return spec.final_action, args, ""      # the final answer
        return parse_action(r)

    def decide(state):
        try:
            action, args, thought = reply(state)
            if (state["steps"] + 1 >= spec.max_steps
                    and action != spec.final_action and is_open(state)):
                # Measured 2026-10-22: told "last step", the model searched
                # again. One more call, asking only for the answer.
                action, args, thought = reply(state, final=True)
        except Exception as e:        # no provider, every provider failed
            return {"done": True,
                    "stop_reason": f"model unavailable: {str(e)[:200]}"}
        return {"history": state["history"] + [{
                    "step": state["steps"] + 1, "action": action,
                    "args": args, "thought": thought, "observation": ""}],
                "steps": state["steps"] + 1}
    return decide


def _act(spec, tools, is_open):
    names = [t["name"] for t in spec.tools()]

    def act(state):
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


# --------------------------------------------------------------- the loop
def run(state, decide, act, state_type, max_steps, use_graph=True):
    """Run the loop to the end. Returns (final state, "langgraph" | "loop")."""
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
    """The same loop without langgraph."""
    while not state["done"]:
        state = {**state, **decide(state)}
        if state["done"]:
            break
        state = {**state, **act(state)}
    return state


def ask_model(ask, system, user):
    """One model call -> the reply as a dict. A reply that is not JSON, or an
    empty answer, is a wasted step ({}); an outage (no provider, every
    provider failed) is raised, for the agent to stop on."""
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
    """A reply -> (action, args, thought). Accepts {"action", "args",
    "thought"} and a native tool call {"name", "arguments"}; drops the
    prefix gpt-oss puts on tool names it was trained on
    ("repo_browser.search" -> "search")."""
    if "action" not in reply and "name" in reply:
        reply = {"action": reply.get("name"),
                 "args": reply.get("arguments") or {}}
    # a model sometimes wraps its whole reply in a made-up "json" tool:
    # {"action": "json", "args": {"thought", "action", "args"}} - unwrap it
    inner = reply.get("args")
    if (str(reply.get("action", "")).strip().lower() in ("json", "response")
            and isinstance(inner, dict) and "action" in inner):
        reply = inner
    action = str(reply.get("action", "")).strip().lower().split(".")[-1]
    args = reply.get("args") if isinstance(reply.get("args"), dict) else {}
    return action, args, str(reply.get("thought", ""))[:300]
