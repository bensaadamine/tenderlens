"""
THE MODEL - every agent call goes to one pinned model on Groq.

    from tools import llm
    llm.ask_json(system, user, strong=True, tools=[llm.tool(...)], tag="m2_agent")

gpt-oss-120b answers the agents ("strong"); the same model is used for every
measurement, so verdicts do not drift. Groq speaks the OpenAI chat format,
so there is one HTTP call and no SDK: urllib only.

Keys go in .env (never committed):

    GROQ_API_KEY=gsk_...      (free: console.groq.com)
    GROQ_API_KEY2=gsk_...     (optional: a second account, a second daily quota)

THE CACHE. Every answer is saved in knowledge/cache/llm_answers.json, keyed by the
model, the prompt and the tools offered. Asked again, the same question is
answered from there: free, and the same verdict. Offline
(python tenderlens.py --offline ...) only the cache answers; a question it
never saw raises NotCached, so a replay never pays silently.

WHEN A CALL FAILS. The keys are tried in turn. "Too many tokens this
minute": wait as long as the server says, then try again. "Daily quota
used": that key is skipped for the rest of the run. When no key can answer,
RuntimeError: the agents stop the run, and the next run resumes there -
never a silent "no findings".

Every call is logged in knowledge/logs/llm_usage.csv (tokens; cache hits too, with
0 tokens) and every failure in knowledge/logs/llm_errors.csv.

    python tenderlens.py llm           # the keys set, and one test call
    python tenderlens.py llm --usage   # tokens spent, by agent
"""

import csv
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from tools import paths

CACHE_PATH = paths.LLM_CACHE
USAGE_PATH = paths.LLM_USAGE
ERRORS_PATH = paths.LLM_ERRORS

BASE = "https://api.groq.com/openai/v1"
FAST, STRONG = "openai/gpt-oss-20b", "openai/gpt-oss-120b"   # pinned
KEYS = {"GROQ_API_KEY": "groq", "GROQ_API_KEY2": "groq#2"}   # env -> log name
PASSES = 6            # rounds over the keys before giving up
_spent = set()        # keys whose daily quota is used, for this run


class NoProvider(Exception):
    """No API key is set."""


class NotCached(RuntimeError):
    """Offline, and this question was never answered: nothing is sent."""


class EmptyAnswer(RuntimeError):
    """The model answered with nothing usable - not an outage."""


def load_dotenv(path=".env"):
    """KEY=value lines of .env into the environment (never overriding)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            k, sep, v = line.strip().partition("=")
            k = k.replace("export ", "").strip()
            if sep and k and not k.startswith("#") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")


load_dotenv()


def offline():
    """TENDERLENS_OFFLINE=1: answers from the cache only."""
    return os.environ.get("TENDERLENS_OFFLINE") == "1"


def available():
    """The keys that are set (.env)."""
    return [env for env in KEYS if os.environ.get(env)]


def tool(name, description, properties=None, required=None):
    """One tool the model may call: its name, what it does, its arguments."""
    return {"name": name, "description": description,
            "parameters": {"type": "object",
                           "properties": properties or {},
                           "required": list(required or [])}}


# ------------------------------------------------------------------- caching
def _load_cache(path=None):
    path = path or CACHE_PATH
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(cache, path=None):
    path = path or CACHE_PATH
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=1, sort_keys=True)
    os.replace(path + ".tmp", path)


def _key(model, system, user):
    return hashlib.sha256((model + "\x00" + system + "\x00" + user)
                          .encode("utf-8")).hexdigest()[:32]


def cache_key(model, system, user, tools=None):
    """The question's place in the cache: other tools, other question."""
    if tools:
        system += "\x01" + json.dumps(tools, sort_keys=True)
    return _key(model, system, user)


# ------------------------------------------------------------------ the call
def ask(system, user, strong=False, max_tokens=1500, tools=None, tag="",
        meta=None, timeout=60, verbose=False):
    """The model's answer, as text: from the cache if this question was
    asked before, else from Groq (and then saved). A tool call comes back
    as JSON text {"thought", "action", "args"}. meta (a dict) is filled
    with {"provider", "model", "cached"}."""
    model = STRONG if strong else FAST
    key = cache_key(model, system, user, tools)
    meta = {} if meta is None else meta
    hit = (_load_cache().get(key) or {}).get("answer", "")
    if hit.strip():
        _log_usage(tag, model, {}, cached=True)
        meta.update(provider="groq", model=model, cached=True)
        return hit
    if offline():
        raise NotCached(f"not in the cache (offline replay, {tag or 'llm'})")
    if not available():
        raise NoProvider("set GROQ_API_KEY (free at console.groq.com)")
    answer = _call(model, system, user, max_tokens, tools, tag, timeout,
                   verbose)
    cache = _load_cache()
    cache[key] = {"provider": "groq", "model": model, "answer": answer}
    _save_cache(cache)
    meta.update(provider="groq", model=model, cached=False)
    return answer


def _call(model, system, user, max_tokens, tools, tag, timeout, verbose):
    """Try the keys in turn until one answers (see WHEN A CALL FAILS)."""
    errors = []
    for _ in range(PASSES):
        wait, again = 0.0, False
        for env in [e for e in available() if e not in _spent]:
            name = KEYS[env]
            try:
                answer, usage = _post(env, model, system, user, max_tokens,
                                      tools, timeout)
            except urllib.error.HTTPError as e:
                body = _http_body(e)
                _log_error(tag, name, model, f"HTTP {e.code}", body)
                slip = _tool_slip(body) if e.code == 400 else None
                if slip:                  # a tool call, inside the error
                    answer, usage = slip, {}
                elif e.code == 400 and tools and re.search(
                        r"tool|function", body, re.I):
                    tools, again = None, True     # ask again, prompt alone
                    errors.append(f"{name}: tools refused")
                    continue
                elif e.code == 429 and re.search(r"per ?day", body, re.I):
                    _spent.add(env)
                    errors.append(f"{name}: daily quota used")
                    continue
                elif e.code == 429:
                    wait = max(wait, _retry_after(e))
                    errors.append(f"{name}: too many tokens this minute")
                    continue
                elif e.code == 404 or re.search(
                        r"decommission|model.{0,40}not found", body, re.I):
                    raise RuntimeError(
                        f"{name}: pinned model {model} is not served any "
                        f"more (HTTP {e.code}) - update FAST/STRONG in "
                        f"tools/llm.py and re-run the evals")
                else:
                    errors.append(f"{name}: HTTP {e.code}")
                    continue
            except Exception as e:        # network, timeout
                _log_error(tag, name, model, type(e).__name__, str(e))
                errors.append(f"{name}: {type(e).__name__}")
                continue
            _log_usage(tag, model, usage, cached=False,
                       estimate=len(system + user + answer) // 4)
            if answer.strip():
                if verbose:
                    print(f"    [{name}/{model}]")
                return answer
            # a reasoning model that ran out of room answers nothing:
            # ask again with more room (never cache an empty answer)
            _log_error(tag, name, model, "empty answer", "")
            errors.append(f"{name}: empty answer")
            max_tokens, again = min(max_tokens * 4, 16000), True
        if wait:
            if verbose:
                print(f"    [groq] waiting {wait:.0f}s")
            time.sleep(wait)
        elif not again:
            break
    msg = "every provider failed -> " + "; ".join(errors[-4:])
    if errors and errors[-1].endswith("empty answer"):
        raise EmptyAnswer(msg)
    raise RuntimeError(msg)


def _post(env, model, system, user, max_tokens, tools=None, timeout=60):
    """One request to Groq -> (answer text, usage)."""
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0.0,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    if tools:
        body["tools"] = [{"type": "function", "function": t} for t in tools]
    req = urllib.request.Request(
        BASE + "/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": "Bearer " + os.environ[env],
                 "Content-Type": "application/json",
                 "User-Agent": "TenderLens/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    msg = data["choices"][0].get("message") or {}
    if msg.get("tool_calls"):
        return tool_answer(msg), data.get("usage") or {}
    return (msg.get("content") or "").strip() or _json_in_reasoning(msg), \
        data.get("usage") or {}


def tool_answer(msg):
    """A native tool call as the JSON the agents read:
    {"thought", "action", "args"}. One action per step: the first call."""
    fn = ((msg.get("tool_calls") or [{}])[0]).get("function") or {}
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError:
            args = {}
    return json.dumps({"thought": (msg.get("content") or "")[:300],
                       "action": fn.get("name") or "",
                       "args": args if isinstance(args, dict) else {}},
                      ensure_ascii=False)


def _json_in_reasoning(msg):
    """gpt-oss sometimes leaves its answer in its reasoning text: the last
    JSON object there with an "action", else ""."""
    text = msg.get("reasoning") or msg.get("reasoning_content") or ""
    found = ""
    for m in re.finditer(r"\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}", text):
        try:
            if "action" in json.loads(m.group(0)):
                found = m.group(0)
        except (ValueError, TypeError):
            pass
    return found


def _tool_slip(body):
    """Groq's "tool_use_failed" error carries the model's tool call: the
    call, as JSON text, else None."""
    if "tool_use_failed" not in body:
        return None
    try:
        gen = json.loads(body)["error"].get("failed_generation") or ""
        json.loads(gen)
        return gen
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def _http_body(exc):
    try:
        return exc.read(4000).decode("utf-8", "replace")
    except Exception:
        return ""


def _retry_after(exc):
    """Seconds the server asks us to wait (at most a minute)."""
    try:
        return min(float(exc.headers.get("retry-after")), 60.0)
    except (TypeError, ValueError, AttributeError):
        return 10.0


# ---------------------------------------------------------------- JSON
RE_JSON = re.compile(r"\{.*\}|\[.*\]", re.S)


def ask_json(system, user, **kw):
    """ask(), with the answer read as JSON (``` fences and prose around it
    are dropped)."""
    raw = ask(system, user, **kw)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.S)
    try:
        return json.loads(text)
    except ValueError:
        m = RE_JSON.search(text)
        if not m:
            raise ValueError(f"no JSON in answer: {raw[:200]}")
        return json.loads(m.group(0))


def json_asker(models, **kw):
    """An agent's (system, user) -> JSON function. It counts in `models` (a
    Counter) which model answered each call; kw goes to ask_json."""
    def call(system, user, **more):
        meta = {}
        try:
            return ask_json(system, user, meta=meta, **dict(kw, **more))
        finally:
            if meta:
                models[f"{meta['provider']}/{meta['model']}"] += 1
    return call


# ------------------------------------------------------------- the logs
USAGE_COLS = ["ts", "tag", "provider", "model", "cached", "prompt_tokens",
              "completion_tokens", "total_tokens", "estimated"]


def _append(path, cols, row):
    """One row at the end of a CSV log. Never breaks a run."""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            if new:
                w.writerow(cols)
            w.writerow(row)
    except OSError:
        pass


def _log_usage(tag, model, usage, cached, estimate=0):
    """One row per call; a cache hit too, with 0 tokens - so the log shows
    what the cache saved."""
    total = usage.get("total_tokens")
    _append(USAGE_PATH, USAGE_COLS, [
        time.strftime("%Y-%m-%dT%H:%M:%S"), tag or "", "groq", model,
        int(cached), usage.get("prompt_tokens", ""),
        usage.get("completion_tokens", ""),
        total if total is not None else (0 if cached else estimate),
        int(total is None and not cached)])


def _log_error(tag, name, model, error, detail=""):
    _append(ERRORS_PATH, ["ts", "tag", "provider", "model", "error",
                          "detail"],
            [time.strftime("%Y-%m-%dT%H:%M:%S"), tag or "", name, model,
             error, " ".join(str(detail).split())[:300]])


def usage_rows(path=None):
    """Every row of the token log, in order."""
    path = path or USAGE_PATH
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return list(csv.DictReader(line.replace("\0", "") for line in f))


def _tokens(r):
    try:
        return int(float(r.get("total_tokens") or 0))
    except ValueError:
        return 0


def agent_tokens(rows):
    """Tokens the agents used in these rows (usage_rows()[start:])."""
    return sum(_tokens(r) for r in rows
               if (r.get("tag") or "").endswith("_agent"))


def answers_by_model(rows):
    """{provider/model: calls} for the agents' calls in these rows."""
    out = {}
    for r in rows:
        if (r.get("tag") or "").endswith("_agent"):
            k = f"{r.get('provider')}/{r.get('model')}"
            out[k] = out.get(k, 0) + 1
    return out


# ---------------------------------------------------------------------- main
def main():
    if "--usage" in sys.argv:
        by_tag = {}
        for r in usage_rows():
            d = by_tag.setdefault(r.get("tag") or "(none)", [0, 0, 0])
            d[0] += 1
            d[1] += r.get("cached") == "1"
            d[2] += _tokens(r)
        print(f"  {'tag':24s} {'calls':>6} {'cached':>7} {'tokens':>9}")
        for t, (n, c, tok) in sorted(by_tag.items(), key=lambda x: -x[1][2]):
            print(f"  {t:24s} {n:6d} {c:7d} {tok:9,}")
        return 0
    if not available():
        print("No key. Free key: https://console.groq.com, then in .env:")
        print("  GROQ_API_KEY=gsk_...")
        return 1
    print(f"keys: {', '.join(KEYS[e] for e in available())}; "
          f"model: {STRONG}\ntesting ...")
    try:
        print("  ->", ask_json("You answer only with JSON.",
                               'Is "Leica" a company? Answer {"company": '
                               'true or false}.', verbose=True,
                               tag="selftest"))
    except Exception as e:
        print(f"  failed: {type(e).__name__}: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
