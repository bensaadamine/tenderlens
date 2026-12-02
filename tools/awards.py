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

# The award file on disk.
AWARDS = paths.AWARDS

# Where CanadaBuys publishes it.
AWARDS_URL = ("https://canadabuys.canada.ca/opendata/pub/"
              "awardNoticeComplete-avisAttributionComplet.csv")

# The award file's columns that are read (English where there are two).
COLUMNS = {"ref": "referenceNumber-numeroReference",
           "sol": "solicitationNumber-numeroSollicitation",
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
           "postal": "supplierAddressPostalCode-fournisseurAdresseCodePostal",
           "city": "supplierAddressCity-fournisseurAdresseVille-eng",
           "end_user": "endUserEntitiesName-nomEntitesUtilisateurFinal-eng",
           "region": "regionsOfDelivery-regionsLivraison-eng",
           "start": "contractStartDate-contratDateDebut",
           "end": "contractEndDate-dateFinContrat"}

# The notice file's columns used to find a tender's award.
C_SOL_TENDER = "solicitationNumber-numeroSollicitation"

# The notice's title.
C_TITLE_TENDER = "title-titre-eng"

# The notice's goods codes.
C_UNSPSC_TENDER = "unspsc"

# The notice's buyer.
C_BUYER_TENDER = "contractingEntityName-nomEntitContractante-eng"

# Words too common in titles to show two notices are the same purchase.
TITLE_COMMON = {"with", "from", "services", "supply", "delivery", "canada",
                "national", "various", "equipment"}

# Legal-form suffixes: "ACME TRUCKS INC." and "Acme Trucks Inc" are one
# supplier. Nothing smarter: merging two companies would invent the very
# concentration M3 reports.
RE_SUFFIX = re.compile(
    r"\b(inc|incorporated|ltd|ltee|ltée|limited|corp|corporation|co|company"
    r"|llc|lp|ulc|srl|sa|gmbh)\b\.?", re.I)

# The suffix of a revised solicitation number ("/A", "-B", "Version B").
RE_SOL_SUFFIX = re.compile(r"(?:VERSION[A-Z0-9]+|[/\-_][A-Z0-9]{1,3}|(?<=\d)[A-Z])$")


def norm_name(s):
    """A company or buyer name in capitals, without legal-form suffixes or
    punctuation."""
    s = (s or "").upper()
    s = RE_SUFFIX.sub(" ", s)
    s = re.sub(r"[^A-Z0-9À-Ÿ ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_sol(s):
    """A solicitation number in capitals, without spaces."""
    return re.sub(r"\s+", "", (s or "")).upper()


def base_sol(s):
    """A solicitation number without its revision suffix (whole when the
    rest would be too short)."""
    s = norm_sol(s)
    b = RE_SOL_SUFFIX.sub("", s)
    return b if len(b) >= 6 else s


def norm_postal(s):
    """A postal code: letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def first_unspsc4(raw):
    """The first 4-digit goods family in a field that may hold several
    codes."""
    for t in re.split(r"[\r\n,;|\s]+", raw or ""):
        d = re.sub(r"\D", "", t)
        if len(d) >= 4:
            return d[:4]
    return ""


def fetch(path=AWARDS, url=AWARDS_URL):
    """Download the award notices, unless the file is already there."""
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


def cell(r, k):
    """A row's value in one of COLUMNS, stripped ("" if the column is
    absent)."""
    return (r.get(COLUMNS[k]) or "").strip()


def load_graph(path=AWARDS):
    """Index the awards; None if the file is absent (M3 then says it is
    unavailable). An award re-published with an amendment counts once."""
    if not os.path.exists(path):
        return None
    by_sol = collections.defaultdict(list)
    by_ref = collections.defaultdict(list)
    by_base = collections.defaultdict(list)
    seen = set()
    bg = collections.Counter()
    bsg = collections.Counter()
    sb = collections.defaultdict(collections.Counter)
    bgs = collections.defaultdict(set)
    full_names = {}
    postal = collections.defaultdict(collections.Counter)
    city = collections.defaultdict(collections.Counter)
    at_postal = collections.defaultdict(set)
    by_sup = collections.defaultdict(list)
    n = 0
    with io.open(path, encoding="utf-8-sig", errors="replace",
                 newline="") as f:
        rd = csv.DictReader(f)
        missing = [COLUMNS[k] for k in ("supplier", "buyer")
                   if COLUMNS[k] not in (rd.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path}: no column {', '.join(missing)} - has "
                             f"CanadaBuys renamed it? Update COLUMNS.")
        for r in rd:
            n += 1
            sup_raw, buy_raw = cell(r, "supplier"), cell(r, "buyer")
            if not sup_raw or not buy_raw:
                continue
            sup, buy = norm_name(sup_raw), norm_name(buy_raw)
            full_names.setdefault(sup, sup_raw)
            sol, ref = norm_sol(cell(r, "sol")), cell(r, "ref")
            grp = first_unspsc4(cell(r, "unspsc"))
            rec = {"supplier": sup, "supplier_name": sup_raw, "buyer": buy,
                   "buyer_name": buy_raw, "group": grp,
                   "value": cell(r, "total"), "date": cell(r, "date")[:10],
                   "sol": sol, "ref": ref, "title": cell(r, "title")}
            pc = norm_postal(cell(r, "postal"))
            if pc:
                postal[sup][pc] += 1
                at_postal[pc].add(sup)
            if cell(r, "city"):
                city[sup][cell(r, "city").title()] += 1
            if sol:
                by_sol[sol].append(rec)
                by_base[base_sol(sol)].append(rec)
            if ref:
                by_ref[ref].append(rec)
            if (sol or ref, sup) in seen:
                continue
            seen.add((sol or ref, sup))
            by_sup[sup].append(rec)
            bg[(buy, grp)] += 1
            bsg[(buy, sup, grp)] += 1
            sb[sup][buy] += 1
            bgs[(buy, grp)].add(sup)
    return {"rows": n, "by_sol": by_sol, "by_ref": by_ref, "by_base": by_base,
            "bg": bg, "bsg": bsg, "sb": sb, "bgs": bgs, "names": full_names,
            "postal": postal, "city": city, "at_postal": at_postal,
            "by_sup": by_sup}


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
        buyer = norm_name((notice_row or {}).get(C_BUYER_TENDER))
        recs = same_purchase(notice_row, [
            r for r in graph["by_base"].get(base_sol(sol), [])
            if buyer and r["buyer"] == buyer])
        if recs:
            return recs, ("solicitation number, ignoring its /A, /B or "
                          "version suffix")
    return [], ""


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
            rec = {k: cell(r, k) for k in COLUMNS}
            rec["date"] = (r.get(COLUMNS["date"]) or "")[:10]
            rec["value"] = money(rec["total"]) or money(rec["amount"])
            rec["buyer_key"] = key(rec["buyer"])
            rec["supplier_key"] = key(rec["supplier"])
            rec["id"] = rec["contract"] or rec["ref"]
            amend = int(re.sub(r"\D", "", rec["amend"]) or 0)
            old = best.get(rec["id"])
            if old is None or (amend, rec["date"]) >= (old[0],
                                                       old[1]["date"]):
                best[rec["id"]] = (amend, rec)
    return [rec for _, rec in best.values()]


def main():
    """Command line: download the award file, or count its rows."""
    ap = argparse.ArgumentParser(description="the award file")
    ap.add_argument("--fetch", action="store_true",
                    help="download the award notices (run on Windows)")
    a = ap.parse_args()
    if a.fetch:
        fetch()
        return
    g = load_graph()
    if g is None:
        sys.exit(f"missing {AWARDS} - run with --fetch first")
    print(f"{g['rows']:,} award rows")


if __name__ == "__main__":
    main()
