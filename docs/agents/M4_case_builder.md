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

Check (`m4_checks.py`, `--m4-checks`): before ranking a case **that has a brand finding**, the titles of the winner's other awards (every spelling M3 accepted) that mention each brand are shown. They change nothing: shown, never counted.

No brand finding → nothing runs.

What stays in code: all routing (`build_case`); M2's and M3's own checks; the case-page text ("Checked again before ranking", written from the check results). The checks add no claim.

**History of the checks.**
- Until 2026-11-26 a first check sent each brand finding back to the M2 agent for a second read. The system always runs with the M2 agent, which already letters every finding, so that re-read had nothing to do: removed (user decision).
- It mattered only with M2 on rules alone. Measured there (73 labelled tenders, 2026-11-04; the measurement script was removed with the re-read): rules only 9 flagged, 7 false; every check in a fixed order 2 flagged, 0 false; a model choosing the checks 4 flagged, 2 false (it skipped two re-reads). That is why the order is fixed and not chosen by a model (removed 2026-11-24).
- Until 2026-12-02 a spellings check asked the M3 agent again for the winner's other spellings. It was skipped whenever `--m3-agent` had run, and every run with the checks has it: it ran in 0 of 928 stored cases. Measured before removing it: on the 8 cases it would have reached, no spelling it could look at contains the brand, so no route could change. Removed (user decision).
- M4 does not find lock-ins the rules missed; that is the M2 agent's job (8 of 8 on the held-out set).

## How it decides
Three rules on the brands found in the documents (2026-12-02, user decision; before, points per kind of claim against thresholds - the same route on all 906 stored cases and the 14 demo cases, and the same case text):
- **Alert:** two brands required without an equivalent, or a brand that is the winner's.
- **Watch:** one brand.
- **Close:** everything else. What the buyer declared (advance award notice, limited tendering), the notice dates (short window) and context (no trade agreement, supplier history) are shown on the case, never route it. One difference with the points: limited tendering plus a short window, with no brand, was a watch and is now a close (no such case in the data).
- **Not an audit case:** an advance contract award notice closes (user decision 2026-11-24).
- A claim counts only if its source is **attached** (an origin and the words) **and checked** — the words found in the document by M2 (or by the M2 agent's quote test), or copied by code from the notice field (M1) or the award records (M3). Otherwise it is shown as unverified (`unverified_because`). Each claim carries `source_attached` and `verified`.
- Brand = winner is checked against every supplier the award notices name for the tender, not only the newest.
- **The queue's order:** alert, watch, close; then more brands first; then newest first.

## Output
`build_case(m1, m2, m3)` returns:
- `route`, `brands` (how many brands were found: orders the queue)
- `claims` — each with a plain sentence (`plain`), its nature (*Declared by the buyer / Found in the documents / Context / Award history*), source, verified or not; the auditor's page links each claim's kind to its rule of law (`tools/laws.py`)
- `narrative` — the case page text: why it is listed, what could not be checked, the supplier's history
- `followups` — what M4 checked again; `m4_checks` — mode, number of checks, note
- `award`, `trace` (with `M4` when the checks ran)

The pipeline (`pipeline/one_tender.py`, `pipeline/stream.py`) writes every case to the family's knowledge base (`knowledge/kb/<family>/cases.jsonl`); the auditor's page shows them.

## Run it
Through the pipeline (`python tenderlens.py tender <ref>`, `python tenderlens.py run --group <code>`). Add `--m4-checks` to show the winner's other awards (award file, no model). No model answering → the run stops and resumes from that tender (`Settings(on_outage="keep")` routes the case as it stands).

Tests (no data, no network): `python -m tests.test_agents` (rules), `python -m tests.test_m4_checks` (the check, a fake award look-up).

## Rules it must keep
- Never writes "fraud". Strongest wording: *"the competition on this contract does not appear to have been genuine, for these reasons, at these locations."*
- Declared signals and context never make an alert, and never make a watch on their own.
- A change of routing gets a switch restoring the old rule until it is measured; settled switches are removed (git keeps them).
- The checks only ask; code decides. A check's result changes the case only through `build_case`.
