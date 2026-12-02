# TenderLens — plan (updated 2026-11-30, after the validation)

## What we present
An assistant for a federal auditor: it clears most purchases with quoted evidence and builds a case file for the few worth a look, each reason tied to its rule of law. Four agents, one presenter each:

| Agent | Decides | Measured |
|---|---|---|
| 1. Spec auditor (M2) | a brand required without "or equivalent"? | held-out 37 of 37 (rules, then local Gemma, then the agent) |
| 2. Supplier identity (M3) | are these spellings one company? | stored decisions, auditor can overrule |
| 3. Split-purchase agent | one need cut into contracts under $25,000? | rules alone 10 of 15 against blind labels; agent to measure |
| 4. Coordinator (M4) | alert / watch / close, after the winner's spellings are checked | routing rules from measured errors; a model choosing the checks was worse (2 false alarms vs 0) |

Around them: M1 (rules, the notice) and the rules assistant (local Gemma, the law texts).

## After the validation (2026-11-30): simpler code
The teacher found the code too long and too hard to explain. Done:
- **Removed:** level 2 (numbers against peer tenders: 0 of 803 cases used it), the 70/30 installation (it only fed level 2: a family's first run now reads its past tenders with the rules), the synthetic test (brands planted mechanically: an upper bound, hard to defend), the HTML queue files (the page shows the cases), M3's column guessing (the award file's columns are known).
- **Simpler:** the model client (`tools/llm.py`, 691 → 432 lines): keys tried in turn, the server's wait respected; the same cache keys, so every replay still works.
- **Added:** OCR for scanned pages and full reading of Excel files (`prepare/extract_text.py`).
- **A local model instead of patched rules** (decision 67): M2's rules added one by one after errors, and the Wikidata check of every name, handed to Gemma on our computer (`tools/brands.py` 725 → 477 lines). Measured first: no real lock-in lost, the Groq agent sees about a third of the names; held-out with the agent 37/37.
- **Docling reads new PDFs** (decision 69): page layout, tables and OCR from an open-source reader, each page read top to bottom. On the held-out tenders the brand rules find the same 8 of 8 lock-ins on its text; the flagged camera tender (2510) gives the same case. Older tenders keep their text.
- **Every file reviewed** (2026-11-30 to 12-02), each checked identical before and after: one model in `tools/llm.py`; `tools/awards.py` with one column table; `tools/wikidata.py` without its old cache cases; `tools/documents.py` holding the section rules (`sections.py` merged in, its level-2 parts removed); `prepare/fetch_docs.py` keeping only what the system uses (`--only <families>`); the notice profile moved to `deliverables/crispdm/` (`prepare notices` only downloads); `pipeline/stream.py` and `one_tender.py` cleaned. Files with under 30 removable lines were left as they are.
- **Clearer folders:** `data/` (downloaded and extracted), `knowledge/` (what the system keeps), `results/` (what we show); every path in `tools/paths.py`.
- System code (agents, tools, pipeline, prepare): 10,584 → about 7,290 lines. Same results: demo routes (agents unchanged), held-out 37/37, law search 13/15, split rules 10/15.

## Left
1. **Once, on Windows:** `python tenderlens.py prepare text --upgrade` — OCR on the 292 documents with scanned pages and full reading of the 355 Excel files (about an hour). Then `python tenderlens.py demo` and `python tenderlens.py eval m2 --agent --split holdout` online: 1 demo tender and 4 held-out tenders have new text, so their agent answers must be asked again.
2. The first weekly `update` after these changes: Gemma reads the "Award not found" list once (about an hour, then cached) and Docling downloads its models once.
3. A feature to replace level 2 (to discuss).
4. `python tenderlens.py eval splits --agent --redo` — agent 3 with the specific-quote rule.

Report and slides: another team member.

## Dropped, with reasons
- Level 2, the comparison of numbers with peer tenders: built, measured, never used by a case (2026-11-30).
- The synthetic test: mechanical insertions give an upper bound only; the labelled real sets measure better (2026-11-30).
- Lead and critic agents: the lead's planning would be fake (always run every check), and a model choosing the checks was already measured worse; a critic built to clear findings would clear real ones.
- Contract value growth after the award: the award file keeps one row per contract, earlier values are overwritten.
- Complaints to the trade tribunal as ground truth: about 70 a year for all federal purchasing, mostly services; too few in our goods families. Future work.
- A database for the knowledge bases: 12 MB for 6 families, every page in 0.15–0.3 s, append-only files that a crash cannot corrupt. Future work at a much larger scale.
