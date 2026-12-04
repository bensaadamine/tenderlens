# M1 — Screener

**Code:** `agents/m1_screener.py`

## Role
Reads only the **tender notice** (one row of the CanadaBuys feed), never a document, and lists what it says about the bidding window and the trade agreements. Rules, not an agent: the notice says exactly what it says. It runs on every tender that passes the gate.

## Goal
List the notice's facts, each with the notice field as evidence. They are **shown** on a case and never route it (M4 routes on brands found in the documents). M1 gives no verdict (decision 28).

## Input
- `data/tenders.csv`: the notice feed (one row per tender).
- `data/text/`: only to count the tender's documents.

## What it looks for

| Signal | When | Kind |
|---|---|---|
| Short bidding window | the days from publication to closing are well below the usual window of **tenders run the same way** (same procurement method; median over the whole feed, at least 20 notices) | weak: shown on the case |
| Short window in selective tendering | the same, but only pre-qualified suppliers bid, so a short window is normal | info |
| Window not comparable | fewer than 20 notices use this method | info |
| No trade agreement | the trade-agreements field says "None": the rule against naming brands does not apply | weak: shown on the case |

Info signals are not on the case: they appear only in the case's timeline (M1 line).

## Helpers for the gate
The gate (`pipeline/one_tender.py`, decision 33) decides before anything is read whether a tender is processed. M1 gives it three helpers:
- `is_acan`: an advance contract award notice (method or notice type) is not an audit case.
- `no_contract_reason`: a cancelled tender, a request for information or for a supply arrangement cannot lead to a contract; an open tender not yet.
- `has_documents`: a tender without documents is not read.

The download (`prepare/fetch_docs.py`) uses the first two, so it fetches only the documents the gate can read now; a tender still open is fetched by the update that follows its closing.

## Tools
None external. The usual window per method (`method_windows`) is computed once over the whole feed.

## Output
`screen(reference)` returns a dict:
- `signals`: each with `signal`, `weight` (weak or info), `why`, `evidence` (the notice field)
- `reference`, `title`, `entity`, `method`, `notice_type`, `status`, `published`, `window_days`, `documents`

On the case page, each signal links to its rule of law (`tools/laws.py`): the bidding window to CFTA art. 511; "no trade agreement" to CFTA art. 504(3).

## Run it
M1 has no command of its own. To see it on one tender, with M2–M4:
```bash
python tenderlens.py tender cb-794-30035090
```

## Rules it must keep
- Never judges a tender rigged: it only lists the notice's facts with their source.
- A bidding window is always compared with its own procurement method.
