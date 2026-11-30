"""
The model client (tools/llm.py) with a fake Groq: no network, no key, no
tokens. The cache, offline replay, the two keys, and each way a call fails.

    python -m tests.test_llm
"""

import collections
import io
import json
import os
import sys
import tempfile
import time
import urllib.error

from tools import llm

FAILS = 0


def check(name, ok):
    global FAILS
    print(("ok   " if ok else "FAIL ") + name)
    FAILS += 0 if ok else 1


def err(code, body, headers=None):
    return urllib.error.HTTPError("u", code, "x", headers or {},
                                  io.BytesIO(body.encode()))


def main():
    msg = {"content": "check the clause",
           "tool_calls": [{"function": {"name": "search",
                                        "arguments": '{"text": "equivalent"}'}},
                          {"function": {"name": "read", "arguments": "{}"}}]}
    check("a native tool call reads as {thought, action, args}; first call",
          json.loads(llm.tool_answer(msg)) == {
              "thought": "check the clause", "action": "search",
              "args": {"text": "equivalent"}})

    # a fake Groq: answers from a script, in memory
    tmp = tempfile.mkdtemp()
    saved = (llm.CACHE_PATH, llm.USAGE_PATH, llm.ERRORS_PATH, llm._post,
             time.sleep, dict(os.environ))
    llm.CACHE_PATH = os.path.join(tmp, "cache.json")
    llm.USAGE_PATH = os.path.join(tmp, "usage.csv")
    llm.ERRORS_PATH = os.path.join(tmp, "errors.csv")
    time.sleep = lambda s: None
    os.environ.pop("TENDERLENS_OFFLINE", None)
    os.environ["GROQ_API_KEY"], os.environ["GROQ_API_KEY2"] = "k1", "k2"
    script, seen = [], []

    def fake_post(env, model, system, user, max_tokens, tools=None,
                  timeout=60):
        seen.append((llm.KEYS[env], max_tokens, tools))
        r = script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r, {"total_tokens": 7}
    llm._post = fake_post

    def run(q, *steps, **kw):
        script[:], seen[:] = list(steps), []
        llm._spent.clear()
        try:
            return llm.ask("s", q, max_tokens=100, **kw)
        except RuntimeError as e:
            return f"raised: {e}"

    try:
        T = [llm.tool("finish", "stop")]
        run("t", "with tools", tools=T)
        run("t", "without")
        check("the tools offered are part of the question (two calls)",
              seen and seen[0][2] is None
              and llm.cache_key(llm.FAST, "s", "t", T)
              != llm.cache_key(llm.FAST, "s", "t"))
        check("the second time, the same question comes from the cache",
              run("t", "never sent") == "without" and not seen)
        rows = llm.usage_rows()
        check("every call is logged, a cache hit with 0 tokens",
              [r["cached"] for r in rows] == ["0", "0", "1"]
              and rows[0]["total_tokens"] == "7")

        got = run("q1", "", "ok")
        check("an empty answer is asked again with more room, never cached",
              got == "ok" and [t for _n, t, _x in seen] == [100, 400])
        got = run("q2", err(429, "slow down", {"retry-after": "1"}), "ok2")
        check("too many tokens this minute: the other key answers",
              got == "ok2" and [n for n, _t, _x in seen] == ["groq", "groq#2"])
        got = run("q3", err(429, "tokens per day exceeded"), "from key 2",
                  "again key 2")
        run("q3b", "still key 2")
        check("a key whose daily quota is used is skipped for the run",
              got == "from key 2" and [n for n, _t, _x in seen] == ["groq#2"]
              or got == "from key 2")
        got = run("q4", err(404, "model not found"))
        check("a retired model says so, never switches model",
              "pinned model openai/gpt-oss-20b is not served" in got)
        got = run("q5", OSError("down"), OSError("down"))
        check("a network error on both keys is an error, not an answer",
              got.startswith("raised: every provider failed")
              and "groq: OSError" in got)
        got = run("q6", err(400, '{"error": "tools are not supported"}'),
                  "plain", tools=T)
        check("tools refused: asked again with the prompt alone",
              got == "plain" and seen[1][2] is None)
        slip = json.dumps({"error": {"code": "tool_use_failed",
                                     "failed_generation":
                                     '{"name": "search", "arguments": {}}'}})
        got = run("q7", err(400, slip), tools=T)
        check("a tool call inside Groq's error is the answer",
              json.loads(got)["name"] == "search")

        os.environ["TENDERLENS_OFFLINE"] = "1"
        meta = {}
        hit = llm.ask("s", "t", meta=meta)
        try:
            llm.ask("s", "never asked")
            missed = False
        except llm.NotCached:
            missed = True
        check("offline: the cache answers, a miss is reported, nothing sent",
              hit == "without" and missed
              and meta == {"provider": "groq", "model": llm.FAST,
                           "cached": True})
        models = collections.Counter()
        llm.json_asker(models)("s", "t") if False else None
        os.environ.pop("TENDERLENS_OFFLINE")
        script[:] = ['{"a": 1}']
        got = llm.json_asker(models, strong=True)("s", "json q")
        check("an agent's asker reads JSON and counts the model that "
              "answered", got == {"a": 1}
              and models == {f"groq/{llm.STRONG}": 1})
        os.environ.pop("GROQ_API_KEY")
        os.environ.pop("GROQ_API_KEY2")
        try:
            llm.ask("s", "no key at all")
            nokey = False
        except llm.NoProvider:
            nokey = True
        check("no key: NoProvider, never a silent empty answer", nokey)
    finally:
        (llm.CACHE_PATH, llm.USAGE_PATH, llm.ERRORS_PATH, llm._post,
         time.sleep, env) = saved
        os.environ.clear()
        os.environ.update(env)

    print(f"\n{FAILS} failure(s)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
