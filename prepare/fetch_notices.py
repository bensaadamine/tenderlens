"""
TENDER NOTICES - download CanadaBuys's notice file (about 185 MB) once; the
weekly update downloads it again (pipeline/update.py).

    python tenderlens.py prepare notices

Writes data/tenders.csv; a file already there is kept. (The first study of
this file - what is bought and how, bidding windows, attachments, category
depth - is deliverables/crispdm/profile_tenders.py.)
"""

import os

import requests
from tools import paths

# Where CanadaBuys publishes the notices (in full, every day).
FEED = ("https://canadabuys.canada.ca/opendata/pub/"
        "tenderNoticeComplete-avisAppelOffresComplet.csv")


def download(path=paths.TENDERS):
    """Download the notice file to path."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    print("Downloading tender notices (~185 MB)...")
    with requests.get(FEED, stream=True, timeout=900,
                      headers={"User-Agent": "TenderLens/0.1"}) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            done = 0
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if done % (20 << 20) < (1 << 20):
                    print(f"  {done/1e6:.0f} MB")
    print(f"  saved {os.path.getsize(path)/1e6:.0f} MB")


def main():
    """Command line: download the notice file unless it is there."""
    if os.path.exists(paths.TENDERS):
        print(f"{paths.TENDERS} already present - not re-downloading")
        return 0
    download()
    return 0
