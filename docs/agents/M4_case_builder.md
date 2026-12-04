# M4 — Coordinator (agent 4)

**Code:** `agents/m4_case_builder.py` 

## Role
The coordinator of the chain. Takes what M1, M2 and M3 found about one tender, shows the winner's other awards, checks that every claim can be verified, decides **alert / watch / close**, and writes the case the auditor reads. It has no model of its own.

## Goal
A ranked queue an auditor can trust: every line in a case points to a source a person can open.

## Input
The three results: `m1` (notice signals), `m2` (document findings), `m3` (award and history).

## Tools
Rules (`m4_case_builder.py`): one check of its own, **is the brand the specification requires the company that won?** (`brand_matches_winner`), against the winner's name and the other spellings M3 accepted as the same company.

Check (`m4_checks.py`, award file, no model): when M2 found a brand, M4 searches the winner's other awards (under every spelling M3 accepted) for titles that mention that brand, and shows up to 4 on the case. No brand finding → nothing runs.

It gives the human auditor more context to decide. A winner that often sells the required brand can mean the specification was written for that supplier, or simply that it is a normal dealer of what the buyer needs: only the auditor can tell. So it is **shown, never counted**: it adds no claim and never changes the route, which `build_case` alone decides.



## How it decides
Three rules on the brands found in the documents (2026-12-02, user decision; before, points per kind of claim against thresholds - the same route on all 906 stored cases and the 14 demo cases, and the same case text):
- **Alert:** two brands required without an equivalent, or a brand that is the winner's.
- **Watch:** one brand.
- **Close:** everything else. The notice dates (short window) and context (no trade agreement, supplier history) are shown on the case, never route it. One difference with the points: limited tendering plus a short window, with no brand, was a watch and is now a close (no such case in the data).
- **Not an audit case:** an advance contract award notice closes (user decision 2026-11-24).
- A claim counts only if its source is **attached** (an origin and the words) **and checked** — the words found in the document by M2 (or by the M2 agent's quote test), or copied by code from the notice field (M1) or the award records (M3). Otherwise it is shown as unverified (`unverified_because`). Each claim carries `source_attached` and `verified`.
- Brand = winner is checked against every supplier the award notices name for the tender, not only the newest.
- **The queue's order:** alert, watch, close; then more brands first; then newest first.

## Output
`build_case(m1, m2, m3)` returns:
- `route`, `brands` (how many brands were found: orders the queue)
- `claims` — each with a plain sentence (`plain`), its nature (*Found in the documents / From the notice dates / Context / Award history*), source, verified or not; the auditor's page links each claim's kind to its rule of law (`tools/laws.py`)
- `narrative` — the case page text: why it is listed, what could not be checked, the supplier's history
- `followups` — what M4 checked again; `m4_checks` — mode, number of checks, note
- `award`, `trace` (with `M4` when the checks ran)

The pipeline (`pipeline/one_tender.py`, `pipeline/stream.py`) writes every case to the family's knowledge base (`knowledge/kb/<family>/cases.jsonl`); the auditor's page shows them.

## Run it
Through the pipeline (`python tenderlens.py tender <ref>`, `python tenderlens.py run --group <code>`). No model answering → the run stops and resumes from that tender (`Settings(on_outage="keep")` routes the case as it stands).

Tests (no data, no network): `python -m tests.test_agents` (rules), `python -m tests.test_m4_checks` (the check, a fake award look-up).

## Rules it must keep
- Never writes "fraud". Strongest wording: *"the competition on this contract does not appear to have been genuine, for these reasons, at these locations."*
- Notice signals and context never make an alert or a watch.
- A change of routing gets a switch restoring the old rule until it is measured; settled switches are removed (git keeps them).
- The checks only ask; code decides. A check's result changes the case only through `build_case`.
