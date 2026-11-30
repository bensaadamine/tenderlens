"""
WIKIDATA - is this name a company? A tool of the M2 agent.

    verify_brand(name) -> True   a company or a brand
                          False  not one (a place, a work, a standard...)
                          None   unknown

Each name is looked up once and cached (knowledge/cache/), so it costs
nothing the next time. Wikidata is reachable only from Windows; offline,
only cached names are answered.
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from tools import paths

# Saved verdicts, one per name (lowercase).
CACHE_PATH = paths.BRAND_CACHE

# Wikidata's search address.
WD_API = "https://www.wikidata.org/w/api.php"

# How we introduce ourselves to Wikidata.
UA = "TenderLens/0.1 (academic research)"

# Seconds between two look-ups: Wikidata refuses bursts.
PAUSE = 0.3

# A description that is only a person's name: makers are often named after
# people ("Bendix", "Allison"), so it leaves the name unknown.
RE_PERSON_NAME = re.compile(
    r"\b(?:given name|surname|family name|male given name|female given name)\b",
    re.I)

# A description of a company or a brand.
RE_IS_BRAND = re.compile(
    r"\b(?:compan(?:y|ies)|corporation|corp\.?|incorporated|manufactur\w*|"
    r"brand|marque|enterprise|business|firm|automaker|automobile make|"
    r"conglomerate|multinational|subsidiary|producer|trademark|"
    r"product line|model of|series of)\b", re.I)

# A description of something that is not a company.
RE_NOT_BRAND = re.compile(
    r"\b(?:given name|surname|family name|human|person|city|town|village|"
    r"municipalit|province|state|country|river|lake|mountain|island|"
    r"hormone|protein|gene|chemical|disease|species|genus|film|movie|"
    r"album|song|novel|book|band\b|footballer|politician|writer|actor|"
    r"unit of|number|year|month|language|letter of|standard\b)\b", re.I)


def _load_cache():
    """Every saved verdict."""
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(cache):
    """Write the saved verdicts whole."""
    os.makedirs(os.path.dirname(CACHE_PATH) or ".", exist_ok=True)
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=1, sort_keys=True)


def _decide(hits, key):
    """Verdict from Wikidata's search hits -> (True|False|None, label,
    description). Only an exact label or alias counts. A company wins,
    unless the name is also an ordinary word (an entry whose own label is
    the name in lowercase: "room", "approval"); a person's name alone, or no
    exact match, leaves it unknown."""
    exact = [h for h in hits
             if (h.get("label", "") or "").lower() == key
             or ((h.get("match") or {}).get("text", "") or "").lower() == key]
    if not exact:
        return None, "", "(no exact match on Wikidata)"
    brand_hit = ordinary = None
    for h in exact:
        desc = h.get("description", "") or ""
        label = h.get("label", "") or ""
        if RE_IS_BRAND.search(desc) and not RE_NOT_BRAND.search(desc) \
                and not label[:1].islower():
            brand_hit = brand_hit or h
        elif label[:1].islower() and not RE_NOT_BRAND.search(desc) \
                and label == key:
            ordinary = ordinary or h
    if brand_hit and ordinary:
        return None, ordinary.get("label", ""), (
            "ordinary word as well as a company: "
            + (ordinary.get("description", "") or "")[:80])
    if ordinary:
        return None, ordinary.get("label", ""), (
            "ordinary word: " + (ordinary.get("description", "") or "")[:80])
    if brand_hit:
        return True, brand_hit.get("label", ""), \
            brand_hit.get("description", "") or ""
    h = exact[0]
    desc = h.get("description", "") or ""
    if all(RE_PERSON_NAME.search(x.get("description", "") or "")
           for x in exact):
        return None, h.get("label", ""), "person's name only: " + desc
    if all(RE_NOT_BRAND.search(x.get("description", "") or "")
           for x in exact):
        if RE_PERSON_NAME.search(desc) and len(desc.split()) <= 4:
            return None, h.get("label", ""), desc
        return False, h.get("label", ""), desc
    return None, h.get("label", ""), desc


def verify_brand(name, offline=False):
    """True / False / None (unknown): from the cache, else from Wikidata
    (then saved). A network failure answers None and is never saved."""
    cache = _load_cache()
    key = name.lower()
    if key in cache:
        return cache[key].get("brand")
    if offline:
        return None
    url = (WD_API + "?action=wbsearchentities&format=json&language=en"
           "&uselang=en&limit=10&type=item&search="
           + urllib.parse.quote(name))
    hits = None
    for wait in (0, 2, 5, 10):
        time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                hits = json.load(r).get("search", [])
            break
        except Exception:
            continue
    if hits is None:
        return None
    time.sleep(PAUSE)
    verdict, label, desc = _decide(hits, key)
    cache[key] = {"brand": verdict, "label": label, "description": desc}
    _save_cache(cache)
    return verdict
