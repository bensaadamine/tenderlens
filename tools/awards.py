"""
THE AWARD FILE - CanadaBuys award notices: who won what, from whom.

Read two ways:
    load_graph()     every award row, indexed for M3 (by solicitation and
                     reference number, buyer -> supplier counts, addresses)
                     and for the gate (pipeline/one_tender.gate: was this
                     tender awarded? find_award)
    load_records()   one record per contract, its newest amendment, for the
                     split-purchase agent

    python tenderlens.py awards --fetch       # download it (Windows)
    python tenderlens.py awards --columns     # check its columns
"""

import argparse
import collections
import csv
import io
import os
import re
import sys
import urllib.request

from tools import names
from tools import paths

csv.field_size_limit(10_000_000)

AWARDS = paths.AWARDS
AWARDS_URL = ("https://canadabuys.canada.ca/opendata/pub/"
              "awardNoticeComplete-avisAttributionComplet.csv")

C_SOL_TENDER = "solicitationNumber-numeroSollicitation"
C_TITLE_TENDER = "title-titre-eng"
# Words too common in titles to show two notices are the same purchase.
TITLE_COMMON = {"with", "from", "services", "supply", "delivery", "canada",
                "national", "various", "equipment"}
C_UNSPSC_TENDER = "unspsc"

# Legal-form suffixes stripped so "ACME TRUCKS INC." and "Acme Trucks Inc"
# count as one supplier. Nothing smarter than that: merging two different
# companies would invent exactly the concentration this module reports.
RE_SUFFIX = re.compile(
    r"\b(inc|incorporated|ltd|ltee|ltée|limited|corp|corporation|co|company"
    r"|llc|lp|ulc|srl|sa|gmbh)\b\.?", re.I)


def norm_name(s):
    s = (s or "").upper()
    s = RE_SUFFIX.sub(" ", s)
    s = re.sub(r"[^A-Z0-9À-Ÿ ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Measured 2026-10-22: 18 of 2510's and 31 of 4110's unmatched tenders are
# the same tender with its number written differently in the award file
# ("W8476-246744/A" vs "/B", "23-58204" vs "23-58204 Version B"). A third
# lookup ignores that suffix, and only accepts an award from the SAME buyer.
RE_SOL_SUFFIX = re.compile(r"(?:VERSION[A-Z0-9]+|[/\-_][A-Z0-9]{1,3}|(?<=\d)[A-Z])$")


def base_sol(s):
    s = norm_sol(s)
    b = RE_SOL_SUFFIX.sub("", s)
    return b if len(b) >= 6 else s


def norm_postal(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def norm_sol(s):
    return re.sub(r"\s+", "", (s or "")).upper()


def first_unspsc4(raw):
    for t in re.split(r"[\r\n,;|\s]+", raw or ""):
        d = re.sub(r"\D", "", t)
        if len(d) >= 4:
            return d[:4]
    return ""


# ------------------------------------------------------------------ fetch
def fetch(path=AWARDS, url=AWARDS_URL):
    """Download the award notices once. Resumable in the only sense that
    matters: if the file is there, nothing is downloaded."""
    if os.path.exists(path):
        print(f"{path} already present - not re-downloading")
        return
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".part"
    print(f"downloading {url}")
    req = urllib.request.Request(url, headers={
        "User-Agent": "TenderLens/0.1 (academic research)"})
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    os.replace(tmp, path)
    print(f"-> {path} ({os.path.getsize(path)/1e6:.0f} MB)")


# ------------------------------------------------------------- the columns
# The award file's columns M3 reads (CanadaBuys award notices, English).
COLUMNS = {"ref": "referenceNumber-numeroReference",
           "sol": "solicitationNumber-numeroSollicitation",
           "supplier": "supplierLegalName-nomLegalFournisseur-eng",
           "buyer": "contractingEntityName-nomEntitContractante-eng",
           "value": "totalContractValue-valeurTotaleContrat",
           "date": "contractAwardDate-dateAttributionContrat",
           "unspsc": "unspsc",
           "postal": "supplierAddressPostalCode-fournisseurAdresseCodePostal",
           "city": "supplierAddressCity-fournisseurAdresseVille-eng",
           "title": "title-titre-eng"}


# ------------------------------------------------------------------ graph
def load_graph(path=AWARDS):
    """Index the awards. Returns None if the file is absent - M3 then
    reports itself unavailable instead of failing the whole pipeline."""
    if not os.path.exists(path):
        return None
    with io.open(path, encoding="utf-8-sig", errors="replace",
                 newline="") as f:
        rd = csv.DictReader(f)
        missing = [c for k, c in COLUMNS.items() if k in ("supplier", "buyer")
                   and c not in (rd.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path}: no column {', '.join(missing)} - has "
                             f"CanadaBuys renamed it? Update COLUMNS.")
        have = set(rd.fieldnames or [])
        cols = {k: c if c in have else None for k, c in COLUMNS.items()}
        by_sol = collections.defaultdict(list)
        by_ref = collections.defaultdict(list)
        by_base = collections.defaultdict(list)
        # one count per (contract, supplier): an award notice re-published
        # with an amendment is not a second award
        seen = set()
        bg = collections.Counter()          # (buyer, grp) -> awards
        bsg = collections.Counter()         # (buyer, supplier, grp)
        sb = collections.defaultdict(collections.Counter)  # supplier->buyers
        bgs = collections.defaultdict(set)  # (buyer, grp) -> suppliers
        names = {}
        postal = collections.defaultdict(collections.Counter)  # sup -> codes
        city = collections.defaultdict(collections.Counter)    # sup -> cities
        at_postal = collections.defaultdict(set)   # code -> supplier names
        by_sup = collections.defaultdict(list)     # sup -> its award records
        n = 0
        for r in rd:
            n += 1
            sup_raw = (r.get(cols["supplier"]) or "").strip()
            buy_raw = (r.get(cols["buyer"]) or "").strip()
            if not sup_raw or not buy_raw:
                continue
            sup, buy = norm_name(sup_raw), norm_name(buy_raw)
            names.setdefault(sup, sup_raw)
            sol = norm_sol(r.get(cols["sol"])) if cols["sol"] else ""
            ref = (r.get(cols["ref"]) or "").strip() if cols["ref"] else ""
            grp = first_unspsc4(r.get(cols["unspsc"])) if cols["unspsc"] else ""
            rec = {"supplier": sup, "supplier_name": sup_raw, "buyer": buy,
                   "buyer_name": buy_raw, "group": grp,
                   "value": (r.get(cols["value"]) or "").strip()
                   if cols["value"] else "",
                   "date": (r.get(cols["date"]) or "")[:10]
                   if cols["date"] else "",
                   "sol": sol, "ref": ref,
                   "title": (r.get(cols["title"]) or "").strip()
                   if cols.get("title") else ""}
            pc = norm_postal(r.get(cols["postal"])) if cols.get("postal") \
                else ""
            if pc:
                postal[sup][pc] += 1
                at_postal[pc].add(sup)
            if cols.get("city") and (r.get(cols["city"]) or "").strip():
                city[sup][r[cols["city"]].strip().title()] += 1
            if sol:
                by_sol[sol].append(rec)
                by_base[base_sol(sol)].append(rec)
            if ref:
                by_ref[ref].append(rec)
            key = (sol or ref, sup)
            if key in seen:
                continue
            seen.add(key)
            by_sup[sup].append(rec)
            bg[(buy, grp)] += 1
            bsg[(buy, sup, grp)] += 1
            sb[sup][buy] += 1
            bgs[(buy, grp)].add(sup)
    return {"cols": cols, "rows": n, "by_sol": by_sol, "by_ref": by_ref,
            "by_base": by_base,
            "bg": bg, "bsg": bsg, "sb": sb, "bgs": bgs, "names": names,
            "postal": postal, "city": city, "at_postal": at_postal,
            "by_sup": by_sup}


# ------------------------------------------------------- finding an award
def title_words(title):
    """The meaningful words of a title: 4 letters or more, common ones out."""
    return set(re.findall(r"[a-z]{4,}", (title or "").lower())) - TITLE_COMMON


def same_purchase(notice_row, recs):
    """The award rows whose title shares a meaningful word with the tender's.
    Buyers reuse solicitation numbers (NRC's 25-58191 is both laboratory
    equipment and an inspection contract), so a number alone is not proof."""
    words = title_words((notice_row or {}).get(C_TITLE_TENDER))
    return [r for r in recs if words & title_words(r.get("title"))]


def find_award(reference, notice_row, graph):
    """The award rows of this tender, and how they were found: by
    solicitation number, else by reference number, else by the solicitation
    number without its /A, /B or version suffix, same buyer only. A match by
    solicitation number counts only if the titles share a word
    (same_purchase). ([], "") when none. The selection of tenders
    (pipeline/one_tender.gate) uses the same lookup, so "awarded" means the
    same thing everywhere."""
    if graph is None:
        return [], ""
    sol = norm_sol((notice_row or {}).get(C_SOL_TENDER))
    recs = same_purchase(notice_row,
                         graph["by_sol"].get(sol, []) if sol else [])
    if recs:
        return recs, "solicitation number"
    recs = graph["by_ref"].get(reference, [])
    if recs:
        return recs, "reference number"
    if sol and graph.get("by_base"):
        buyer = norm_name((notice_row or {}).get(
            "contractingEntityName-nomEntitContractante-eng"))
        recs = same_purchase(notice_row, [
            r for r in graph["by_base"].get(base_sol(sol), [])
            if buyer and r["buyer"] == buyer])
        if recs:
            return recs, ("solicitation number, ignoring its /A, /B or "
                          "version suffix")
    return [], ""


# ------------------------------------------------------------ contracts
CONTRACT_COLUMNS = {"ref": "referenceNumber-numeroReference",
                    "contract": "contractNumber-numeroContrat",
                    "amend": "amendmentNumber-numeroModification",
                    "date": "contractAwardDate-dateAttributionContrat",
                    "amount": "contractAmount-montantContrat",
                    "total": "totalContractValue-valeurTotaleContrat",
                    "method": "procurementMethod-methodeApprovisionnement-eng",
                    "cat": "procurementCategory-categorieApprovisionnement",
                    "unspsc": "unspsc",
                    "title": "title-titre-eng",
                    "desc": "awardDescription-descriptionAttribution-eng",
                    "buyer": "contractingEntityName-nomEntitContractante-eng",
                    "supplier": "supplierLegalName-nomLegalFournisseur-eng",
                    "end_user": "endUserEntitiesName-nomEntitesUtilisateurFinal-eng",
                    "region": "regionsOfDelivery-regionsLivraison-eng",
                    "start": "contractStartDate-contratDateDebut",
                    "end": "contractEndDate-dateFinContrat"}


def money(s):
    """'33,175.49' / '33175.49' / '$1 234,50' -> float; 0.0 if empty.
    Three digits after a lone comma are thousands (decision 23)."""
    s = re.sub(r"[^\d.,]", "", s or "")
    if "," in s and "." in s:
        s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = head.replace(",", "") + ("" if len(tail) == 3 else ".") + tail
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def key(s):
    """A buyer's or supplier's name as its words (tools/names.py)."""
    return " ".join(names.words(s))


def load_records(path=AWARDS):
    """One record per contract, its newest amendment (the split agent)."""
    best = {}
    with io.open(path, encoding="utf-8-sig", errors="replace",
                 newline="") as f:
        for r in csv.DictReader(f):
            d = (r.get(CONTRACT_COLUMNS["date"]) or "")[:10]
            rec = {k: (r.get(col) or "").strip() for k, col in CONTRACT_COLUMNS.items()}
            rec["date"] = d
            rec["value"] = money(rec["total"]) or money(rec["amount"])
            rec["buyer_key"] = key(rec["buyer"])
            rec["supplier_key"] = key(rec["supplier"])
            rec["id"] = rec["contract"] or rec["ref"]
            amend = int(re.sub(r"\D", "", rec["amend"]) or 0)
            old = best.get(rec["id"])
            if old is None or (amend, d) >= (old[0], old[1]["date"]):
                best[rec["id"]] = (amend, rec)
    return [rec for _, rec in best.values()]


def main():
    ap = argparse.ArgumentParser(description="the award file")
    ap.add_argument("--fetch", action="store_true",
                    help="download the award notices (run on Windows)")
    ap.add_argument("--columns", action="store_true",
                    help="show the columns read")
    ap.add_argument("--awards", default=AWARDS)
    a = ap.parse_args()
    if a.fetch:
        fetch(a.awards)
        return
    g = load_graph(a.awards)
    if g is None:
        sys.exit(f"missing {a.awards} - run with --fetch first")
    print(f"{g['rows']:,} award rows")
    for k, v in g["cols"].items():
        print(f"  {k:9} <- {v}")


if __name__ == "__main__":
    main()
