# M3 — Supplier identity (agent 2)

**Code:** `agents/m3_investigator.py`, agent `agents/m3_agent.py`

## Role
Reads the **award notices** (who won each contract) and answers, for one tender: who won it, and is that a pattern for this buyer?

## Goal
Add the second half of the classic picture: a specification narrowed to one product (M2) **and** a buyer who keeps choosing the same supplier.

## Input
- `data/awards.csv`: CanadaBuys award notices, downloaded once with `awards --fetch` (on Windows).
- The tender's notice row (to find its solicitation number).

## Tools
An in-memory index built once per run from the award file (`tools/awards.load_graph`), no database: buyer + category → awards, buyer + supplier + category → awards, supplier → buyers, supplier → postal codes and cities. The award lookup (`tools/awards.find_award`) is shared with the gate and the split agent.

## Steps
1. **Depth 1, always:** find the award; count this buyer's awards in the category and the winner's share.
   A match by solicitation number counts only if the award's title shares a meaningful word with the tender's: buyers reuse their numbers (12 of 404 tenders in 2510/4110 had been matched to another purchase's award).
   When several award rows match, the **newest** is the award (ties: supplier name), never the file's row order; every distinct supplier is listed in `award.winners`.
2. **Depth 2, only if** the winner got **≥ 50 % of ≥ 3** awards: look at the supplier's other buyers.
   - less than half of its awards come from this buyer → `recurring_supplier`
   - half or more → `dependent_supplier`

## The M3 agent (`--agent`)
The award file writes one company several ways ("Agilent Technologies" / "Agilent Technologies Canada", "Olympus NDT Canada" / "Evident Canada" after a rebrand), and different companies share one address. Counting spellings apart hides a recurring winner; merging two companies invents one. The agent decides, for the winner, which other spellings are the same company.

- **Tools:** `variants` (other names at the same postal code or with the same first word, with city and award count), `decide`, `finish`. LangGraph loop (plain loop without langgraph), 6 steps; the last call has no tools. Tools are called natively (`llm.tool` schemas).
- **Only when it matters:** offered spellings are those that also won from this buyer in this category (they change the share); the agent is asked once per tender.
- **Kept in code:** only names the tools showed can be decided; "same" needs a shared postal code **with the winner itself** (no chains through an accepted spelling), or names equal once generic words are dropped ("Canada", "Group"…); a joint venture is never the same as a partner; the counts are computed in code.
- **Stored:** every decision goes to `knowledge/supplier_spellings.csv` (`winner, name, verdict, reason, decided_by, date`) and is never asked again, for the whole group of spellings judged the same company, so a merged spelling that later wins a tender reuses the group's decisions. **The auditor can overrule** by adding a row with `decided_by = auditor`.
- The case page says which spellings were counted together.
- No model (quota used): the run stops and resumes later, as for M2.

## Output
`investigate(reference, notice_row, graph)` returns:
- `award`: supplier, buyer, buyer's awards in the category, winner's count and share, number of suppliers; `winners` (all suppliers of the tender), `other_spellings` (counted with the winner), `match` (how the award was found)
- `findings`: `recurring_supplier` / `dependent_supplier`, always labelled **context**
- `trace`

## Run it
M3 has no command of its own. To see it on one tender, with M1, M2 and M4 (two spellings of the winner counted together, then depth 2):
```bash
python tenderlens.py awards --fetch      # once, on Windows
python tenderlens.py tender cb-378-40403396 --agent
```

## Rules it must keep
- Market concentration is **context, never evidence**: it adds to a case with a document finding and adds nothing alone.
- The award file's column names are fixed in `tools/awards.COLUMNS`; if the supplier or buyer column is missing (CanadaBuys renamed it), the run stops and says so.

## Open work
- Only awarded tenders are read (decision 33). Tenders closed with documents but no award in the file wait on each family's "Award not found" list for a check by hand.
- Spelling variants: the agent's decisions need an auditor's look the first time (`knowledge/supplier_spellings.csv`).
