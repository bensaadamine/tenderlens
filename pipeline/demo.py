"""
THE DEMO - the system on seven chosen tenders, two ways, side by side.

    python tenderlens.py demo             # Windows: online; the first run fills the caches
    python tenderlens.py demo --offline   # anywhere: replays from the caches, no network

Seven real tenders, hand-picked so that each shows one situation (TENDERS
below); every one passes the gate (awarded, with documents), and a tender
the gate would set aside is shown as such, never run. The two setups:

    rules     M1-M4 without the Groq agents (brand names: rules, then Gemma)
    agents    every agent: M2 checks Gemma's findings and the names it left
              open, M3 decides which spellings are the winner's company

Writes results/demo/<stamp>/summary.txt: the table below.
"""


import argparse
import io
import os
import time

from tools import llm
from pipeline import one_tender
from pipeline.settings import Settings
from tools import paths

TENDERS = [
    ("cb-927-97529616", "real lock-in: 'Gamry Reference 3000 ... and 30A "
                        "Booster', no equivalent"),
    ("cb-461-49881165", "the live system's one finding: an Axis camera "
                        "only the agent confirms"),
    ("cb-251-8268519", "real lock-in the rules miss: a Gamry Interface "
                       "5000E required"),
    ("cb-885-45819967", "lock-in in words: 'an approved distributor of "
                        "Applied Test Systems'"),
    ("cb-152-1757339", "false alarm: Hitachi and JEOL are a list of makes"),
    ("cb-452-79263872", "false alarm the agent clears: Gemma reads "
                        "'Supply Arrangement' as a brand"),
    ("cb-147-94499423", "ordinary tender: a shuttle bus, nothing to find"),
]

SETUPS = {
    "rules":   dict(),
    "agents":  dict(agent=True),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--offline", action="store_true",
                    help="no network: Wikidata and every model's answers "
                         "from the caches only; a missing answer is "
                         "reported, never paid")
    ap.add_argument("--setups", nargs="+", choices=list(SETUPS),
                    default=list(SETUPS))
    a = ap.parse_args()
    if a.offline:                     # model answers from the cache only
        os.environ["TENDERLENS_OFFLINE"] = "1"

    shared = one_tender.load_shared(verbose=False)
    notices, _wstats, graph = shared
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = os.path.join(paths.DEMO, stamp)
    os.makedirs(out_dir, exist_ok=True)

    routes, tokens, models = {}, {}, {}
    for name in a.setups:
        start = len(llm.usage_rows())
        for ref, _why in TENDERS:
            gated, _ = one_tender.gate(ref, notices.get(ref), graph)
            if gated != "process":
                routes[name, ref] = f"gate: {gated}"[:13]
                continue
            try:
                c = one_tender.run_one(ref, shared,
                                       Settings(**SETUPS[name]))
                routes[name, ref] = c["route"]
            except one_tender.AGENT_DOWN as e:
                routes[name, ref] = ("not in cache" if a.offline
                                     else "no model")
                print(f"  {name} {ref}: {str(e)[:120]}")
            print(f"  {name:8} {ref:18} {routes[name, ref]}")
        tokens[name] = llm.agent_tokens(llm.usage_rows()[start:])
        models[name] = llm.answers_by_model(llm.usage_rows()[start:])

    w = max(len(why) for _, why in TENDERS)
    lines = [f"TenderLens demo - {stamp}"
             f"{' - replayed offline' if a.offline else ''}", "",
             f"{'tender':18} {'why it is here':{w}}  "
             + "".join(f"{n:14}" for n in a.setups)]
    for ref, why in TENDERS:
        lines.append(f"{ref:18} {why:{w}}  "
                     + "".join(f"{routes[n, ref]:14}" for n in a.setups))
    lines += ["", f"{'model tokens paid':{19 + w}}  "
              + "".join(f"{tokens[n]:<14,}" for n in a.setups),
              "", "(route; tokens are 0 when every answer came "
              "from the cache)", "", "agent answers by model:"]
    lines += [f"  {n:8} " + (", ".join(f"{k} {v}" for k, v in
                                      sorted(models[n].items())) or "none")
              for n in a.setups]
    text = "\n".join(lines)
    with io.open(os.path.join(out_dir, "summary.txt"), "w",
                 encoding="utf-8") as f:
        f.write(text + "\n")
    print("\n" + text + f"\n\n-> {out_dir}")


if __name__ == "__main__":
    main()
