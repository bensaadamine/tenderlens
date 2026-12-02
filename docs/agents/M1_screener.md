# M1 — Screener

**Code:** `agents/m1_screener.py` 

## Role
Reads only the **tender notice** (one row of the CanadaBuys feed) — never a document — and lists what it says about the bidding window and the trade agreements. It is cheap and runs on every tender.

## Goal
List, in seconds and with the notice field as evidence, what the notice says: these signals are **shown** on a case, they never put it in the queue. M1 is rules, not an agent: the notice says exactly what it says.

## Input
- `data/tenders.csv` — the notice feed (one row per tender).
- `data/text/` — only to know whether documents exist for the tender.

## What it looks for

| Signal | Meaning | Kind |
|---|---|---|
| Short bidding window | days to respond, compared with **tenders run the same way** (not an absolute number). In **selective tendering** (only pre-qualified suppliers bid) it is shown but does not count | from the notice dates |
| No trade agreement | the rule against naming brands does not apply. Shown, never puts a case in the queue | context |

An Advance Contract Award Notice (ACAN) is **not an audit case** (since 2026-11-24): `is_acan` lets the gate set it aside before anything is read. The ACAN and limited-tendering signals were removed on 2026-12-02 (user decision): in the 803 audited cases of the knowledge base neither appears, since the gate removes advance notices first.

## Tools
None external. Statistics on bidding windows are computed once over the whole feed (`method_windows`).

## Output
`screen(reference)` returns a dict:
- `signals` — each with `signal`, `weight` (weak, or info: shown only in the trace), `why`, `evidence` (the notice field)
- `documents`, `title`, `entity`, `method`, `published`, `window_days`

M1 gives no verdict of its own: every awarded tender with documents is read anyway (decision 28). Its old route (deep / watch / close), which nothing used, was removed on 2026-11-26.

Each signal links, on the case page, to its rule of law: the bidding window to art. 511; "no trade agreement" to art. 504 (`tools/laws.py`).

## Run it alone
```bash
python tenderlens.py tender cb-425-92729935
```

## Rules it must keep
- Never judges a tender rigged — only lists the notice's facts with their source.
- A bidding window is always compared with its own procurement method.

