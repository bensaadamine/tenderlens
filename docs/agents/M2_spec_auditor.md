# M2 — Spec auditor (agent 1)

**Code:** `agents/m2_spec_auditor.py` (the auditor, and the local model's pass) · `agents/m2_agent.py` (its agent) · `tools/brands.py` (brand rules) · `tools/documents.py` (the tender's text) · `tools/local_llm.py` (Gemma) · `tools/wikidata.py` (an agent tool)

## Role
Reads the **specification documents** of one tender and looks for requirements written so that only one product can win.

## Goal
Find, with a quoted line, a departure from the trade-agreement rule: *a specification may name a brand only if it also accepts an equivalent* (Canadian Free Trade Agreement, art. 509; the case page links to it). On the case page the quoted line is shown as the document's own words, marked, and opens the document at that line.

## Input
- `data/text/<group>/<reference>__<document>.txt` — text extracted by `prepare/extract_text.py` (scanned pages read by OCR, marked as such).
- The run flag `--agent` (the Groq agent; its Wikidata tool may look up names not yet cached, except on an `--offline` replay).

## How it works
1. **Rules find candidates** (`tools/brands.py`): brand-like names next to a model code, or named by the sentence itself ("manufactured by X", "approved distributor of X", "genuine X"), **in the requirements section only** (whole document when no section is found), outside bidders' questions. A measurement is not a model code ("ENVIRON 610MM" is French for "about 610 mm"; "350W" is a power). The rules clear a name only with Canada's standard **Equivalent Products** clause ("equivalent in form, fit and function", or its number B3000T): by law it accepts an equivalent for every brand of the tender.
2. **The local model says what each "equivalent" covers** (Gemma; prompt `M2_SCOPE`). Code finds every line speaking of an equivalent ("or equivalent", "or equal", "or better", "for reference only", French too; bidders' questions skipped). Gemma reads each one with the 6 lines above it (an item often ends with its "or equivalent" under its name) and 2 below, and whether it is in a table, and says what an equivalent is accepted for: **these lines**, **this table**, **the whole tender**, or **none** (a refusal, a definition, terms used equivalently, "less than or equal to"), with the exact words as a quote; when unsure, none. **Code, not Gemma, finds the names on those lines** and clears them, so Gemma never names a brand. Refused by code: a quote not in the lines shown; a quote with a negation ("no", "not", "cannot", "without"…); "whole tender" said of a line next to a named item, inside a table, in words about no brand or product, or about standards (Defence's definition of equivalent standards); a table in a text without table marks (only texts read by Docling from 2026-12-03 have them).
3. **A local model letters the rest** (Gemma through Ollama, on this computer: no quota, nothing leaves the machine; prompt `M2_LOCAL` in `agents/prompts.py`). One call per 8 names, each shown with what the tender buys, the sentences about the buyer's equipment and the lines around the name. It gives a–f or "unsure": **a** drops the name, **b–e** clear it, **f** makes a finding, "unsure" or no answer leaves it open. It replaced the rules added one by one after measured errors (buyer's equipment, lists of makes, approved-product lists, operating systems, the tender's own acronyms, web addresses) and the Wikidata check of every name (decision 67). Measured before the change on 201 labelled names: no real lock-in cleared, and the names left for the agent went from 100 to 35 (held-out) and from 48 to 9 (random sample); about 5 to 16 s a tender. It reasons before answering, so it gets room for 4,000 tokens; without reasoning it was faster but cleared 3 real lock-ins. Without Ollama, every name it would letter goes to the agent.
4. **The agent checks the local model's findings and the names it left open** (`--agent`, `agents/m2_agent.py`). Goal: give each of them the auditor's letter, with a quote:

   | | |
   |---|---|
   | a | not a brand (acronym, ordinary word, standard, URL, date, payment term, material grade) |
   | b | a bidder is speaking |
   | c | the buyer's own equipment |
   | d | one of several brands listed |
   | e | an equivalent is accepted |
   | **f** | **brand required, no equivalent → the only letter that becomes a finding** |

   It runs a loop (LangGraph): **decide** (the LLM picks a tool) → **act** (the tool runs) → decide… until every candidate has a letter, it says `finish`, or 8 steps are used. A look-up repeated with the same arguments is answered "already done" once; repeated a second time, that tool is taken out of the agent's menu for the rest of the tender, so it must use another tool or decide (2026-11-29: on the Axis camera it had asked for the same line 5 times).

## Tools the agent chooses from
| Tool | Gives |
|---|---|
| `search` | every line containing a text, bidders' questions marked |
| `read` | the lines around a line |
| `equivalents` | every sentence of the tender accepting an equivalent |
| `wikidata` | whether a name is a company (cached) |
| `classify` | letters + quotes for one or several candidates |
| `finish` | stop; unlettered candidates stay unresolved |

**Shown before its first step, by code:** what the tender buys (the notice title, the document names) and every sentence saying the buyer already has or uses something ("existing", "procured by NRC"…). Its instructions carry the supply test: "f" only if the bidder must supply that brand's product; if the purchase must connect to it, be controlled by it or be based on it, that is "c".

**How the model calls them:** native tool calling, one schema per tool (`llm.tool`); a plain JSON reply still works.

**Who settles each name is recorded** (`decided_by`, shown on the case page under "Brand names checked"): the Equivalent Products clause, the local model (what an "equivalent" covers, with its quote; or its letter's meaning), or the M2 agent. Without the agent (quota spent, "Continue with rules only"), the local model's "f" is a finding.

**One brand, several spellings, one finding:** a spelling joins a shorter finding whose words it holds, in order, anywhere ("FormLabs Form" and "DFS FormLabs" join "Formlabs"; "General Electric" and "General Motors" stay two). The others are listed as `also_written`, and each keeps its own place and quote in the finding's evidence.

**Kept in code, never left to the model:** every verdict must quote text really in the named document (the line recorded is where the quote is); an "f" quote must contain the brand; a refused verdict is explained back to the model; a candidate without a valid letter is **unresolved** — neither a finding nor a clearance.

## Output
`audit(reference, ...)` returns:
- `findings` — each with `kind` (`brand_without_equivalent`), `claim`, `confidence`, `source` {document, location, quoted line}
- `level1` — counts: findings, cleared, unresolved
- `names` — every brand name the tender raised: `result` (finding / open / cleared / dropped) and `decided_by`
- `readable` — False if no text exists
- `trace` — every step, including each agent step (tool, arguments, result)

## Run it alone
```bash
python tenderlens.py tender cb-425-92729935 --agent
```

## How it is checked
- `python -m tests.test_m2_agent` — the agent's rules with a scripted fake model (no network).
- `python tenderlens.py eval m2 [--agent] [--split tuning|holdout|sample]` — labelled names: tuning (`tests/m2_labels.csv`), held-out (`tests/m2_holdout.csv`), and a random sample of 102 real tenders over 6 families (`tests/m2_sample.csv`). Held-out with the agent (online, 2026-12-04): 37 of 37 right, 8 of 8 lock-ins found, no false finding. Without the agent (rules + local model): held-out 34 of 37, sample 159 of 164; the sample's 2 real lock-ins: one left open for the agent, one never a candidate (a model number without its maker).

## Rules it must keep
- Every finding quotes its line; no quote, no finding.
- A name left open (by the local model, or with no answer) is neither a finding nor a clearance.
- A new detection rule gets a switch restoring the old behaviour until it is measured; settled switches are removed, their history is in git.

## Open work
- The local model sometimes reads the buyer's own equipment as "f" (Johnson Controls, cb-952; in the demo, "Supply Arrangement" read as a brand, cb-452): the agent corrects it; without the agent it raises an alert.
- Only 9 real lock-ins in the labelled sets: the local model's safety rests on few cases.
- Cost (local model, no quota): about 2–4 calls per tender with candidates to letter them, plus one call per 8 lines speaking of an equivalent (68 calls for the 96 labelled tenders that need them); tenders with the Equivalent Products clause need none.
