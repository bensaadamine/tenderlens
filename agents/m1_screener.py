"""
M1 - NOTICE RULES. What the notice itself says about one tender: an
advance award notice, a limited-tendering procedure, a bidding window short
for its own method, no trade agreement. Signals only rank a case (M4).
"""
import argparse
import collections
import csv
import io
import json
import os
import re
import statistics
from datetime import datetime
from tools import paths

csv.field_size_limit(10_000_000)


# the notice file
TENDERS = paths.TENDERS
# the documents' text
TEXT_DIR = paths.TEXT

# column: the tender's reference
C_REF = "referenceNumber-numeroReference"
# column: its title
C_TITLE = "title-titre-eng"
# column: publication date
C_PUB = "publicationDate-datePublication"
# column: closing date
C_CLOSE = "tenderClosingDate-appelOffresDateCloture"
# column: procurement method
C_METHOD = "procurementMethod-methodeApprovisionnement-eng"
# column: notice type
C_NOTICE = "noticeType-avisType-eng"
# column: trade agreements
C_TRADE = "tradeAgreements-accordsCommerciaux-eng"
# column: product codes
C_UNSPSC = "unspsc"
# column: the buyer
C_ENTITY = "contractingEntityName-nomEntitContractante-eng"
# column: open, closed, cancelled...
C_STATUS = "tenderStatus-appelOffresStatut-eng"

# an advance contract award notice
RE_ACAN = re.compile(r"advance contract award", re.I)
# a limited-tendering procedure
RE_LIMITED = re.compile(r"limited tendering|non-competitive", re.I)
# selective tendering: only pre-qualified suppliers bid, so a short window is
# normal
RE_SELECTIVE = re.compile(r"selective tendering", re.I)


def is_acan(row):
    """Is this an advance contract award notice (the supplier named in
    advance)?"""
    row = row or {}
    return bool(RE_ACAN.search((row.get(C_METHOD) or "").strip())
                or RE_ACAN.search((row.get(C_NOTICE) or "").strip()))


# how far under its method's usual window a deadline must be to be short
WINDOW_Z = -1.0
# fewer notices than this for a method: no usual window to compare with
MIN_METHOD_N = 20


def parse_date(s):
    """A date in any of the feed's formats, or None."""
    s = (s or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def load_notices(path=TENDERS):
    """Every notice of the feed: {reference: row}."""
    if not os.path.exists(path):
        raise SystemExit(f"missing {path} - run prepare/profile_tenders.py")
    out = {}
    with io.open(path, encoding="utf-8-sig", errors="replace",
                 newline="") as f:
        for r in csv.DictReader(f):
            ref = (r.get(C_REF) or "").strip()
            if ref:
                out[ref] = r
    return out


def window_days(row):
    """Days between publication and closing, or None."""
    a, b = parse_date(row.get(C_PUB)), parse_date(row.get(C_CLOSE))
    if not a or not b:
        return None
    d = (b - a).total_seconds() / 86400.0
    return d if d >= 0 else None


def method_windows(notices):
    """Per procurement method: the usual bidding window (median and spread)."""
    by = collections.defaultdict(list)
    for r in notices.values():
        d = window_days(r)
        if d is not None:
            by[(r.get(C_METHOD) or "").strip()].append(d)
    stats = {}
    for m, ds in by.items():
        if len(ds) < MIN_METHOD_N:
            continue
        med = statistics.median(ds)
        mad = 1.4826 * statistics.median([abs(x - med) for x in ds])
        stats[m] = {"n": len(ds), "median": round(med, 1),
                    "mad": round(mad, 3)}
    return stats


def has_documents(reference, text_dir=None):
    """How many extracted documents this tender has."""
    text_dir = text_dir or TEXT_DIR
    if not os.path.isdir(text_dir):
        return 0
    n = 0
    for grp in os.listdir(text_dir):
        d = os.path.join(text_dir, grp)
        if not os.path.isdir(d):
            continue
        n += sum(1 for f in os.listdir(d) if f.startswith(reference + "__"))
    return n


def screen(reference, notices=None, wstats=None, text_dir=None):
    """The notice's signals for ONE tender, each with its reason."""
    notices = load_notices() if notices is None else notices
    row = notices.get(reference)
    if row is None:
        return {"reference": reference, "error": "not in the notice feed",
                "signals": []}
    wstats = method_windows(notices) if wstats is None else wstats

    method = (row.get(C_METHOD) or "").strip()
    notice = (row.get(C_NOTICE) or "").strip()
    trade = (row.get(C_TRADE) or "").strip()
    signals = []

    if is_acan(row):
        signals.append({
            "signal": "acan", "weight": "strong",
            "why": "Advance Contract Award Notice - the buyer names the "
                   "supplier it intends to award to. Legal, and the place a "
                   "lock-in would live.",
            "evidence": notice or method})
    if RE_LIMITED.search(method):
        signals.append({
            "signal": "limited_tendering_method", "weight": "strong",
            "why": "Procurement method itself forgoes open competition.",
            "evidence": method})

    d = window_days(row)
    st = wstats.get(method)
    if d is not None and st and st["mad"] > 0:
        z = (d - st["median"]) / st["mad"]
        if z <= WINDOW_Z and RE_SELECTIVE.search(method):
            signals.append({
                "signal": "short_window", "weight": "info",
                "why": f"{d:.1f} days against a median of {st['median']}: "
                       f"short, but normal in selective tendering (only "
                       f"suppliers already qualified may bid).",
                "evidence": f"z={z:.2f}"})
        elif z <= WINDOW_Z:
            signals.append({
                "signal": "short_window", "weight": "weak",
                "why": f"{d:.1f} days against a median of {st['median']} "
                       f"for {method!r} (n={st['n']}). Short favours a "
                       f"bidder who already knew.",
                "evidence": f"z={z:.2f}",
                "days": round(d, 1), "median": st["median"]})
    elif d is not None and not st:
        signals.append({"signal": "window_not_comparable", "weight": "info",
                        "why": f"Too few notices on method {method!r} to say "
                               f"what a normal window is.",
                        "evidence": f"{d:.1f} days"})

    if re.match(r"^\s*\*?\s*none\s*$", trade, re.I):
        signals.append({
            "signal": "no_trade_agreement", "weight": "weak",
            "why": "Under no trade agreement, so the CFTA/CETA duty to write "
                   "a functional specification - the duty level 1 checks - "
                   "does not apply here.",
            "evidence": trade})

    strong = [s for s in signals if s["weight"] == "strong"]
    weak = [s for s in signals if s["weight"] == "weak"]

    docs = has_documents(reference, text_dir)

    return {
        "reference": reference,
        "title": (row.get(C_TITLE) or "").strip()[:120],
        "entity": (row.get(C_ENTITY) or "").strip()[:80],
        "method": method, "notice_type": notice,
        "status": (row.get(C_STATUS) or "").strip(),
        "published": (row.get(C_PUB) or "")[:10],
        "window_days": round(d, 1) if d is not None else None,
        "documents": docs,
        "strong": len(strong), "weak": len(weak),
        "signals": signals,
    }


def screen_all(notices=None, only_unspsc4=None, only_with_docs=False,
               text_dir=TEXT_DIR):
    """Every tender of a family, screened, strongest signals first."""
    notices = load_notices() if notices is None else notices
    wstats = method_windows(notices)
    out = []
    for ref, row in notices.items():
        if only_unspsc4:
            code = ""
            for t in re.split(r"[\r\n,;|\s]+", row.get(C_UNSPSC) or ""):
                dd = re.sub(r"\D", "", t)
                if len(dd) >= 4:
                    code = dd
                    break
            if code[:4] != only_unspsc4:
                continue
        res = screen(ref, notices, wstats, text_dir)
        if only_with_docs and not res.get("documents"):
            continue
        out.append(res)
    out.sort(key=lambda r: (-r["strong"], -r["weak"]))
    return out


def main():
    """The command: one tender, or a whole family."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--tender")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--group", help="restrict --all to a UNSPSC-4 group")
    ap.add_argument("--with-docs", action="store_true",
                    help="only tenders whose documents we actually have")
    ap.add_argument("--tenders", default=TENDERS)
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    notices = load_notices(args.tenders)

    if args.all:
        q = screen_all(notices, args.group, args.with_docs)
        if args.json:
            print(json.dumps(q[:args.limit], indent=2))
            return
        with_sig = sum(1 for r in q if r["strong"] or r["weak"])
        print(f"\nscreened {len(q):,} notices"
              + (f" in UNSPSC-4 {args.group}" if args.group else "")
              + f": {with_sig:,} with a signal")
        print(f"\n{'strong weak':12} {'docs':>4}  tender                 signals")
        print("-" * 78)
        for r in q[:args.limit]:
            sig = ",".join(s["signal"] for s in r["signals"]
                           if s["weight"] != "info")
            print(f"{r['strong']:6} {r['weak']:4} {r['documents']:5d}  "
                  f"{r['reference']:22} {sig[:34]}")
        return

    if not args.tender:
        ap.error("--tender or --all")
    res = screen(args.tender, notices)
    if args.json:
        print(json.dumps(res, indent=2))
        return
    if res.get("error"):
        print(res["error"])
        return
    print(f"\n{res['reference']}")
    print(f"  {res['title']}")
    print(f"  {res['entity']}")
    print(f"  {res['method']}  |  published {res['published']}  |  "
          f"window {res['window_days']} d  |  {res['documents']} document(s)\n")
    if not res["signals"]:
        print("  no signal on the notice.")
    for s in res["signals"]:
        print(f"  [{s['weight']:6}] {s['signal']}")
        print(f"           {s['why']}")
        print(f"           evidence: {s['evidence']}\n")


if __name__ == "__main__":
    main()
