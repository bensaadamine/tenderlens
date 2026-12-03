"""
TENDER DOCUMENTS - download the attachments of every tender in the families
named.

Read: goods (*GD) with a UNSPSC code and an attachment on
canadabuys.canada.ca (attachments elsewhere are behind a login), except
advance contract award notices (no audit case reads them). The server
calls every file application/octet-stream, so each one is identified by its
first bytes and renamed to match; an HTML login page is dropped. A URL
already in the manifest with its file on disk is never downloaded again, so
a run can be stopped and started again.

    python tenderlens.py prepare docs --only 2510,4110

Writes data/docs/<unspsc4>/<reference>/<file> and data/docs_manifest.csv
(one row per attachment).
"""

import argparse
import csv
import os
import re
import sys
import threading
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import requests
from agents import m1_screener
from tools import paths

csv.field_size_limit(10_000_000)

# The notice file's columns that are read.
C = {
    "ref": "referenceNumber-numeroReference",
    "sol": "solicitationNumber-numeroSollicitation",
    "title": "title-titre-eng",
    "pub": "publicationDate-datePublication",
    "unspsc": "unspsc",
    "unspsc_desc": "unspscDescription-eng",
    "category": "procurementCategory-categorieApprovisionnement",
    "method": "procurementMethod-methodeApprovisionnement-eng",
    "att": "attachment-piecesJointes-eng",
}

# Procurement categories read: goods.
GOODS = {"GD"}

# The only host whose attachments download directly.
GOOD_HOST = "canadabuys.canada.ca"

# The manifest's columns.
MANIFEST_COLS = [
    "unspsc4", "unspsc8", "unspsc_desc", "reference", "solicitation", "pub_date",
    "method", "title", "url", "local_path", "http_status", "bytes",
    "sniffed", "error",
]

# File kinds downloaded, by the URL's extension (else the first attachment).
EXTS = {".pdf", ".docx", ".doc", ".rtf", ".xlsx", ".xls"}

# Downloads at the same time.
JOBS = 4

# Seconds before a download is given up.
TIMEOUT = 120

# Tries again after a failure.
RETRIES = 2

# A file larger than this (MB) is skipped.
MAX_MB = 80

# Characters Windows refuses in a file name.
WIN_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# A file's first bytes -> its kind (OLE: old .doc and .xls).
MAGIC = (
    (b"%PDF", "pdf"),
    (b"PK\x03\x04", "zip"),
    (b"\xd0\xcf\x11\xe0", "ole"),
    (b"{\\rtf", "rtf"),
    (b"\x89PNG", "png"),
    (b"\xff\xd8\xff", "jpg"),
)

# A tender's attachments are numbered specification first (lower = first).
ATT_PRIORITY = (
    (0, r"annex|appendi|spec|sow|statement[_-]?of[_-]?work|technical|"
        r"requirement|exigence|devis|attach"),
    (1, r"rfp|rfq|itq|ital|rfsa|acan|solicit|tender|invitation"),
    (3, r"amend|modif|addend|revis"),
    (4, r"form|certif|checklist|pricing|price|questionnaire"),
)


def categories(raw):
    """'*GD\\n*SRV' -> {'GD', 'SRV'}"""
    if not raw:
        return set()
    return {t.strip().lstrip("*").strip().upper()
            for t in re.split(r"[\r\n,;|]+", raw) if t.strip()}


def first_unspsc(raw):
    """The feed may hold several codes; take the first all-digit one."""
    if not raw:
        return None
    for t in re.split(r"[\r\n,;|\s]+", raw):
        d = re.sub(r"\D", "", t)
        if len(d) >= 4:
            return d
    return None


def attachment_urls(raw):
    """The field is comma/newline separated; keep only direct-download hosts."""
    if not raw:
        return []
    out, seen = [], set()
    for u in re.split(r"[,;|\s]+", raw.strip()):
        u = u.strip().rstrip(",;")
        if not u.startswith("http") or GOOD_HOST not in u:
            continue
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def safe_component(s, maxlen=90):
    """A string made safe as a Windows file or folder name."""
    s = WIN_BAD.sub("_", (s or "").strip())
    s = re.sub(r"\s+", "_", s).strip(" ._")
    return s[:maxlen] or "unnamed"


def url_filename(url, index):
    """The file name for a tender's index-th attachment."""
    base = url.rsplit("/", 1)[-1].split("?")[0]
    base = safe_component(base, 90)
    root, ext = os.path.splitext(base)
    return f"{index:02d}_{root}{ext.lower()}"


def sniff(head):
    """A file's kind from its first bytes."""
    for sig, kind in MAGIC:
        if head.startswith(sig):
            return kind
    low = head.lstrip()[:400].lower()
    if low.startswith(b"<!doctype html") or low.startswith(b"<html") \
            or b"<head" in low:
        return "html"
    return "unknown"


def zip_flavour(path):
    """What a zip file really is: Word, Excel, PowerPoint or an archive."""
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except Exception:
        return "zip"
    if any(n.startswith("word/") for n in names):
        return "docx"
    if any(n.startswith("xl/") for n in names):
        return "xlsx"
    if any(n.startswith("ppt/") for n in names):
        return "pptx"
    return "zip"


def retype(path, kind):
    """Rename so the extension matches the magic bytes. Returns the new path."""
    want = {"pdf": ".pdf", "docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx",
            "zip": ".zip", "ole": ".doc", "rtf": ".rtf", "png": ".png",
            "jpg": ".jpg"}.get(kind)
    if not want:
        return path
    root, ext = os.path.splitext(path)
    if ext.lower() == want:
        return path
    new = root + want
    try:
        if os.path.exists(new):
            os.remove(path)
        else:
            os.replace(path, new)
        return new
    except OSError:
        return path


def att_rank(url):
    """An attachment's place in the download order (ATT_PRIORITY)."""
    low = url.rsplit("/", 1)[-1].lower()
    for rank, pat in ATT_PRIORITY:
        if re.search(pat, low):
            return rank
    return 2


def scan(families):
    """The usable tenders of these families, from the notice file:
    {family: [tender]}, each with its attachment URLs."""
    cand = defaultdict(list)
    labels = {}
    with open(paths.TENDERS, encoding="utf-8-sig", errors="replace",
              newline="") as f:
        for row in csv.DictReader(f):
            if not categories(row.get(C["category"])) & GOODS:
                continue
            if m1_screener.is_acan(row):
                continue
            att = row.get(C["att"]) or ""
            if GOOD_HOST not in att:
                continue
            u = first_unspsc(row.get(C["unspsc"]))
            if not u or u[:4] not in families:
                continue
            g = u[:4]
            labels.setdefault(g, re.sub(
                r"\s+", " ", (row.get(C["unspsc_desc"]) or "")
                .replace("*", " ")).strip()[:48])
            urls = attachment_urls(att)
            if not urls:
                continue
            cand[g].append({
                "unspsc4": g, "unspsc8": u[:8], "unspsc_desc": labels[g],
                "reference": (row.get(C["ref"]) or "").strip(),
                "solicitation": (row.get(C["sol"]) or "").strip(),
                "pub_date": (row.get(C["pub"]) or "").strip(),
                "method": (row.get(C["method"]) or "").strip(),
                "title": (row.get(C["title"]) or "").strip()[:160],
                "urls": urls,
            })
    return cand


def plan(families):
    """Every attachment to have, newest tenders first: (tender, url, index)."""
    cand = scan(families)
    jobs = []
    for g in sorted(families):
        tenders = sorted((t for t in cand.get(g, []) if t["reference"]),
                         key=lambda t: (t["pub_date"], t["reference"]),
                         reverse=True)
        n = len(jobs)
        for meta in tenders:
            urls = [u for u in meta["urls"]
                    if os.path.splitext(u.split("?")[0])[1].lower() in EXTS]
            urls = sorted(urls or meta["urls"][:1], key=att_rank)
            jobs += [(meta, u, i) for i, u in enumerate(urls, 1)]
        print(f"  {g}: {len(tenders):4d} tenders, {len(jobs) - n:5d} "
              f"attachments")
    return jobs


class Manifest:
    """The downloads so far, one row per URL, appended as they finish."""

    def __init__(self, path):
        """Read the rows already there and open the file to add more."""
        self.path = path
        self.done = {}
        self.lock = threading.Lock()
        if os.path.exists(path):
            with open(path, encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    self.done[r.get("url", "")] = r
        new = not os.path.exists(path)
        self.fh = open(path, "a", encoding="utf-8", newline="")
        self.w = csv.DictWriter(self.fh, fieldnames=MANIFEST_COLS,
                                extrasaction="ignore")
        if new:
            self.w.writeheader()
            self.fh.flush()

    def already(self, url):
        """Is this URL downloaded, its file on disk?"""
        r = self.done.get(url)
        if not r:
            return False
        lp = r.get("local_path") or ""
        if r.get("error"):
            return False
        return bool(lp) and os.path.exists(lp) and os.path.getsize(lp) > 0

    def add(self, row):
        """Append one download's row."""
        with self.lock:
            self.w.writerow(row)
            self.fh.flush()
            self.done[row["url"]] = row

    def close(self):
        """Close the file."""
        self.fh.close()


def fetch_one(sess, meta, url, index, man, stats):
    """Download one attachment, identify it, rename it, record it."""
    folder = os.path.join(paths.DOCS, meta["unspsc4"],
                          safe_component(meta["reference"], 60))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, url_filename(url, index))

    row = dict(meta)
    row.pop("urls", None)
    row.update({"url": url, "local_path": "", "http_status": "",
                "bytes": "", "sniffed": "", "error": ""})

    for attempt in range(RETRIES + 1):
        try:
            with sess.get(url, stream=True, timeout=TIMEOUT,
                          headers={"User-Agent": "TenderLens/0.1"}) as r:
                row["http_status"] = r.status_code
                if r.status_code != 200:
                    row["error"] = f"HTTP {r.status_code}"
                    if r.status_code in (429, 500, 502, 503, 504) \
                            and attempt < RETRIES:
                        time.sleep(2 ** attempt)
                        continue
                    break
                tmp = path + ".part"
                size = 0
                head = b""
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 16):
                        if not chunk:
                            continue
                        if not head:
                            head = chunk[:512]
                        fh.write(chunk)
                        size += len(chunk)
                        if size > MAX_MB * (1 << 20):
                            row["error"] = f"over {MAX_MB} MB"
                            break
                if row["error"]:
                    os.remove(tmp)
                    break

                kind = sniff(head)
                row["bytes"] = size
                if kind == "html":
                    os.remove(tmp)
                    row["sniffed"] = "html"
                    row["error"] = "login/HTML page, not a document"
                    break
                os.replace(tmp, path)
                if kind == "zip":
                    kind = zip_flavour(path)
                row["sniffed"] = kind
                row["local_path"] = retype(path, kind)
                break
        except Exception as e:
            row["error"] = f"{type(e).__name__}: {e}"[:200]
            if attempt < RETRIES:
                time.sleep(2 ** attempt)
                continue
            break

    man.add(row)
    with stats["lock"]:
        stats["n"] += 1
        if row["local_path"]:
            stats["ok"] += 1
            stats["bytes"] += int(row["bytes"] or 0)
        else:
            stats["fail"] += 1
        if stats["n"] % 25 == 0:
            print(f"  {stats['n']:5d}/{stats['total']}  ok={stats['ok']}  "
                  f"fail={stats['fail']}  {stats['bytes']/1e6:.0f} MB")


def main():
    """Command line: download the documents of the families named."""
    ap = argparse.ArgumentParser(description="download the tender documents")
    ap.add_argument("--only", required=True,
                    help="the families (UNSPSC-4 codes), comma separated")
    a = ap.parse_args()
    if not os.path.exists(paths.TENDERS):
        sys.exit(f"missing {paths.TENDERS} - run prepare notices first")
    families = {g.strip() for g in a.only.split(",") if g.strip()}
    os.makedirs(paths.DOCS, exist_ok=True)
    jobs = plan(families)
    man = Manifest(paths.DOCS_MANIFEST)
    todo = [(m, u, i) for (m, u, i) in jobs if not man.already(u)]
    print(f"\n{len(jobs):,} attachments | {len(jobs) - len(todo):,} already "
          f"on disk | {len(todo):,} to fetch")
    stats = {"n": 0, "ok": 0, "fail": 0, "bytes": 0, "total": len(todo),
             "lock": threading.Lock()}
    sess = requests.Session()
    t0 = time.time()
    try:
        with ThreadPoolExecutor(max_workers=JOBS) as pool:
            for meta, url, idx in todo:
                pool.submit(fetch_one, sess, meta, url, idx, man, stats)
    except KeyboardInterrupt:
        print("\ninterrupted - progress is in the manifest, re-run to resume")
    finally:
        man.close()
    print(f"\nDownloaded {stats['ok']:,} files ({stats['bytes']/1e6:.0f} MB) "
          f"in {time.time()-t0:.0f}s | {stats['fail']:,} failed -> "
          f"{paths.DOCS}/")


if __name__ == "__main__":
    main()
