# TenderLens

Reads Canada's published procurement records (CanadaBuys: tender notices, tender documents, award notices) and helps a federal auditor answer one question per contract: **was the competition real, or staged?**

It is an assistant, not a judge: it **clears most purchases with quoted evidence** and builds a **case file for the few worth a look**, each reason tied to its rule of law. It never says "fraud"; a person decides.

Our six families of goods publish about 1,000 notices a year, about 5 readable tenders a week, and real signs of rigging are rare (2 brand lock-ins in a random sample of 102 tenders). Clearing quickly and showing why is the job.

---

## How it works

A **hybrid multi-agent system**: **rules where exactness matters** (what a notice declares, whether a quote is really in a document, routing), **agents where judgement is needed**, and every choice between the two measured. An agent is a model that chooses its own tools, step by step; the code checks what it may conclude.

![How a purchase is checked](docs/architecture.png)

**The four agents** (one presenter each):

| Agent | Reads | Decides | Doc |
|---|---|---|---|
| **1. Spec auditor** (M2) | the tender documents | is this name a brand the bidder must supply, with no "or equivalent"? Rules find the names (and clear them all when the official Equivalent Products clause is there); a local model (Gemma, no quota) says what each "or equivalent" covers - code clears the names there - then letters the rest a–f; the agent checks its findings and what it could not decide, with a checked quote. Held-out: 37 of 37 right | [M2_spec_auditor.md](docs/agents/M2_spec_auditor.md) |
| **2. Supplier identity** (M3) | the award file | are these spellings of the winner one company? Who won, and does this buyer keep choosing them (context) | [M3_investigator.md](docs/agents/M3_investigator.md) |
| **3. Split-purchase agent** | the award file alone | are these contracts, each under the $25,000 limit for buying without bids, one need cut into pieces? | [split_agent.md](docs/agents/split_agent.md) |
| **4. Coordinator** (M4) | what M1–M3 found | gathers the evidence, checks whether a required brand is the winner (under any spelling agent 2 accepted), shows the winner's other awards, checks every quote, decides alert / watch / close with three rules (two brands or the winner's brand: alert; one brand: watch; else close). Its routing rules come from measured errors (declared signals alone sent 194 of 200 tenders to watch) | [M4_case_builder.md](docs/agents/M4_case_builder.md) |

Around them: **M1** (rules) reads the notice: procedure, bidding window, trade agreement ([M1_screener.md](docs/agents/M1_screener.md)). The **rules assistant** answers the auditor's questions from the official law texts (RAG: hybrid search, keywords + local embeddings, then Gemma on a local model), with quotes checked word for word ([rules_agent.md](docs/agents/rules_agent.md)).

**Routing in one line:** only a brand found **in the documents** can raise an **alert**; what the notice says (a short bidding window), award history and "no trade agreement" are shown as **context** and never put a case in the queue. A **split purchase** reaches watch, never alert. Each reason links to its rule of law (`tools/laws.py`).

**Not audit cases:** an advance contract award notice (the supplier was announced and others could object), and anything cancelled, still open or not a purchase. In selective tendering (only pre-qualified suppliers bid), a short window is normal and doesn't count.

---

## Folder layout

```
tenderlens.py          the one command: serve, demo, tender, run, update, splits, ask, test, eval, awards, prepare, llm
pipeline/              one_tender.py (M1–M4 on one tender), stream.py (a family, tender by tender, against its
                       knowledge base), update.py (weekly), demo.py, settings.py (one run's choices)
agents/                m1_screener.py, m2_spec_auditor.py + m2_agent.py, m3_investigator.py + m3_agent.py,
                       m4_case_builder.py + m4_checks.py, split_agent.py, rules_agent.py,
                       agent_loop.py (the loop agents 1–3 share), evidence.py (what M2 and M3 hand to M4)
tools/                 documents.py (text and sections), brands.py (brand rules), awards.py (the award file),
                       wikidata.py, names.py (how names are compared), llm.py (Groq), local_llm.py (Ollama:
                       answers, embeddings), laws.py (the rules of law), law_index.py (search over the law
                       texts), paths.py (where every file is)
prepare/               data preparation: notices → docs → text (with OCR); laws (the official law texts)
interface/             the auditor's page (app.py, data.py, jobs.py, static/)
deliverables/crispdm/  the report's data-understanding work: eda.py (figures), spec_inspection.py (the first
                       study: do the documents carry specifications? not part of the system)
tests/                 offline tests (test_*.py), evaluations (m2_eval.py, law_eval.py), labels
docs/agents/           one page per component; docs/DECISIONS.md (the numbered decisions the code cites);
                       docs/PLAN.md (what is done, what is left)
data/                  not in git: what we download and extract - notices, awards, documents and their text,
                       law pages and their text
knowledge/             not in git: what the system keeps - knowledge bases (kb/), split verdicts,
                       supplier spellings, caches of model answers (cache/), logs (logs/)
results/               not in git: what we show - demo runs, M2 evaluation, law search, split runs,
                       the unseen-family test, the feasibility study
```

Everything starts from `python tenderlens.py <command>` (`-h` for the list); it always works from the repository root. Folders are normal Python packages (`from tools import brands`); a single module runs with `python -m tools.brands ...` from the root.

---

## Setup

```bash
pip install -r requirements.txt     # requests, pdfminer.six, pymupdf, rapidocr-onnxruntime, openpyxl,
                                    # docling (new PDFs; its models download once), langgraph, fastapi, uvicorn
```

No `pandas` needed: the pipeline is the standard library plus those packages.

**Agents 1–3 (Groq).** Keys go in `.env` (never committed): `GROQ_API_KEY=...`, optionally `GROQ_API_KEY2=...` (a second account: same model, twice the calls a minute and the daily quota). Groq's gpt-oss-120b answers every call (`tools/llm.py`); when its daily quota is spent the run stops and the next run resumes there. `python tenderlens.py llm` shows the models; `--usage` the tokens spent.

**The local model (M2's first pass and the rules assistant).** Install [Ollama](https://ollama.com), then `ollama pull gemma4:e4b` (answers) and `ollama pull embeddinggemma` (search by meaning). `TENDERLENS_LOCAL_MODEL`, `TENDERLENS_EMBED_MODEL` and `OLLAMA_URL` can be set in `.env`. Nothing leaves the computer.

**Offline.** `python tenderlens.py --offline <command>` takes model answers from the caches only: a missing one is reported, never paid, and no key is needed.

**Network is needed only on Windows**: downloads (`prepare notices`, `prepare docs`, `prepare laws`, `awards --fetch`), Wikidata and Groq (`--agent`, `splits --agent`).

---

## Running

**The demo** — seven hand-picked real tenders, each showing one situation (real lock-ins, two only the agent confirms, a list of makes, a false alarm the agent clears, an ordinary tender), all passing the gate, each run two ways side by side: rules only; every agent.

```bash
python tenderlens.py demo               # Windows, online: the first run fills the caches
python tenderlens.py demo --offline     # anywhere: replays from the caches, no network
```

Writes `results/demo/<stamp>/summary.txt` (the table).

First time, for one category (example 2510, motor vehicles):

```bash
python tenderlens.py prepare notices                  # notices feed (reuses data/tenders.csv)
python tenderlens.py prepare docs --only 2510
python tenderlens.py prepare text                     # extract text -> data/text/ (new PDFs: Docling)
python tenderlens.py awards --fetch                   # award notices, once
python tenderlens.py run --group 2510                 # its past tenders, rules only (free)
```

Then open the auditor's page (`python tenderlens.py serve`). From then on, the weekly update reads each new tender with the agents.

**Which tenders are processed.** Only a tender that was **awarded** (it has a row in the award file) and **whose documents we hold** goes through M1–M4 and can reach the queue. A cheap check decides it first, from the notice and the award file, before any text is read. The others are only recorded: cancelled tenders, requests for information and supply arrangements are not audit cases; open tenders are checked again on every run; a tender that closed with documents but **no award found** goes on the family's **Award not found** list, for the inspector to check the award by hand (sorted by date, or with the tenders where the rules find a required brand first). When its award appears in the file, the next run processes it. An award found by solicitation number counts only if its title shares a word with the tender's: buyers reuse their numbers.

**The knowledge base** of a family (`knowledge/kb/<family>/`) is its history: every tender read, its case, and where it is now - in the base (closed), in quarantine (alert or watch, waiting for the auditor), or in the trash. A family's first run reads its past tenders with the **rules only** (free); every new tender after that goes through the agents.

**Weekly update** — one command downloads the latest notices, awards and documents, then runs only the tenders not yet in each base (a family read for the first time: its past tenders, rules only), with the agents (`--rules-only` leaves them out), and ends with the split-purchase check on the fresh award file (the agent judges only new groups; `--no-splits` skips it). The download is skipped when it was already done today. On the page, **Get new tenders** first asks which families to read (only they use quota), then shows the update as a track of steps: grey waiting, yellow running ("reading new tender 3 of 9"), green done with its result, red with the problem in plain words and what to do (**Continue with rules only** when the quota is spent, **Try again** otherwise); the commands' output is folded under Details:

```bash
python tenderlens.py update                    # every category with a base; --groups to choose
```

A broken download never replaces the current file; the replaced one is kept in `data/previous/`. To run it every Monday at 08:00 on Windows (once, in a command prompt):

```bat
schtasks /Create /SC WEEKLY /D MON /ST 08:00 /TN TenderLens-update /TR "cmd /c cd /d C:\Users\bensa\dev\tenderlens && python tenderlens.py update >> knowledge\logs\update.log 2>&1"
```

| flag | effect |
|---|---|
| `--agent` | with the agents: the M2 agent letters the brand names left open, a–f with a quote (Wikidata among its tools); the M3 agent decides which spellings of the winner are the same company (LLM). Without it, the rules alone (and the local model) |
| `--reprocess REF… / quarantine / all` | run tenders again with today's code (auditor-judged tenders are kept) |
| `--status` | what is in the knowledge base |
| `--feedback` | apply the auditor's verdicts from `knowledge/kb/<group>/feedback.csv` |

One tender, with every agent's reasoning: `python tenderlens.py tender cb-425-92729935`

**Rules assistant:** `python tenderlens.py prepare laws` (once, Windows: the official texts) · `ollama pull gemma4:e4b` and `ollama pull embeddinggemma` (once: the local models) · `python tenderlens.py ask "Can a buyer split a purchase?"` (`--search-only`: keywords, no model) · `python tenderlens.py eval laws` (the search measured: keywords 8/15, meaning 14/15, hybrid 13/15; hybrid is the default).

**Split purchases** (award file only, every goods category): `python tenderlens.py splits` (groups and the rules' verdict) · `splits --agent` (with the agent) · `eval splits` (compared with blind labels).

Tests (no data, no network): `python tenderlens.py test` runs every `tests/test_*.py`; one alone: `python -m tests.test_agents`.
Measurements: `python tenderlens.py eval m2 [--agent] [--split tuning|holdout|sample]` (M2 against labelled names: tuning, held-out, and a random sample of 102 real tenders).

**Long runs** (agents over a whole category) are done **once, at the end of a category** — not after each fix. Fixes are checked offline on the affected tenders, the demo and the held-out names.

---

## The auditor's page

```bash
python tenderlens.py serve          # opens http://127.0.0.1:8000 (this computer only)
```

A top bar leads to four places.

- **Commands** run with the agents (rules + agents, the Groq quota; the rules assistant uses the local model). **Get new tenders** asks which families to read and shows its steps as a track; if the day's quota is spent, the step says **Model quota used up** and offers **Continue with rules only**. Replaying the agents from the cache (no network, no quota) is for the demo and the tests: `--offline` on the command line.
- **To decide:** every flagged purchase in one list, most serious first: cases from every family, and split purchases waiting for your verdict.
- **Case:** the tender's own words, marked as with a highlighter, opening the document at that line; the rule each reason rests on; the brand names checked and who settled each; your verdict (Mark clean / Confirm); **Move to trash**; how each component reached it (folded).
- **Families:** one row per family: to review, confirmed, cleared, awards not found (check by hand), all tenders; recent commands with their live output.
- **Trash:** tenders taken out. They leave the queues, and runs skip them. **Restore** puts one back where it was; **Delete forever** erases its lines (one "deleted" line stays in the register so the next run does not read it again).
- **Split purchases** (link on Families; new possible splits also appear in To decide): every group under the $25,000 limit as a table of contracts, the rules', the agent's and your verdict; **Split** / **Separate**. Checked by every update; no run button.
- **Rules:** a question box (the rules assistant) and the rules of law behind each signal, with their sources.
- **How it works:** the four agents (what each decides, its tools, what the code keeps, what was measured), with a link to agent activity.

Fonts (Atkinson Hyperlegible Next for the interface, Source Serif 4 for documents and laws, IBM Plex Mono for raw text; SIL Open Font License) are bundled in `interface/static/fonts/`, so the page works offline.

A verdict is applied at once and kept in `feedback.csv`, as `run --feedback` does.

## The auditor's feedback

Each case in the queue is checked by a person:

| letter | meaning | verdict |
|---|---|---|
| a | not a brand (the tender's own acronym, an ordinary word, a standard, a web address, a date) | `clean` |
| b | a bidder is speaking (inside "Question N" … "Answer N") | `clean` |
| c | the buyer's own equipment — the purchase must fit, carry or repair it | `clean` |
| d | a list of several brands | `clean` |
| e | "or equivalent" exists somewhere, including the standard "Equivalent Products … form, fit, function" clause | `clean` |
| f | the brand is required with no equivalent | `confirmed` |

One line per case in `feedback.csv` (`reference,verdict,note,reviewer,date`), then `--feedback`. `clean` cases return to the knowledge base; `confirmed` cases stay apart as real test cases.

---

## Where things stand (2026-11-25)

Six families, each with its history (read by the rules) and its new tenders read with the agents:

| family | cleared, in the base | to review | award not found |
|---|---|---|---|
| 2410 lifting equipment | 59 | 0 | 44 |
| 2510 motor vehicles | 105 | 1 | 76 |
| 4014 valves | 120 | 0 | 30 |
| 4110 laboratory equipment | 208 | 0 | 177 |
| 4111 measuring instruments | 104 | 1 | 79 |
| 5610 furniture | 184 | 0 | 179 |

- **Two cases to review.** 2510: an Axis camera required with no equivalent (probably real). 4111: blood-alcohol kits (false: six containers approved by law; the rules now clear it, the case closes at its next online run).
- **Real lock-ins are rare.** In 102 tenders drawn at random (17 per family), 2 by reading the requirements. The rules raise one of them for the agent ("approved distributor of Applied Test Systems"); the other names a model by part number only.
- **Spec auditor on the held-out names** (never used for tuning): 37 of 37 right, 8 of 8 lock-ins found, no false finding - online run 2026-11-30, with Gemma before the agent.
- **Split purchases:** 15 groups in all goods, blind labels 2 split, 10 separate, 3 unclear. Rules alone: 10 of 15, 3 false splits. Agent (first run): 9 of the 12 it decided, 2 false splits; the quote check stopped 2 more. Its two errors quoted generic phrases ("Office Seating"), so a split quote must now be specific to the group; to re-run.
- **General rules added from measured errors:** furniture call-ups flagged on deadline + "no trade agreement"; French words and measurements read as brands; equivalents accepted in other words; awards matched by a reused solicitation number; lists the buyer calls approved products. On 2026-11-30 the brand rules among them were handed to a local model (Gemma), measured first on 201 labelled names: no real lock-in lost, and the agent sees about a third of the names it saw before.
- **Dropped, with reasons:** contract value growth (the award file keeps one row per contract, old values overwritten); complaints to the trade tribunal as ground truth (about 70 a year for all federal purchasing, too few in our families: future work); level 2, the comparison of numbers with peer tenders (built, measured, found nothing in 803 cases: removed 2026-11-30); the synthetic test (brands planted mechanically in copies of tenders: an upper bound, hard to defend, removed 2026-11-30 - the real labelled sets measure better).

---

## Data source

CanadaBuys open data, no key, English and French, republished daily. Snapshots: `data/tenders.csv` (notices, 2026-10-05) and `data/awards.csv` (award notices).

- The notice feed has no contract value; the award notices carry it (amount, total value, method, supplier) and join to a tender by solicitation number. The award file keeps one row per contract: amendments overwrite the earlier values.
- Only attachments on `canadabuys.canada.ca` are real files; identify them by their first bytes, not their declared type.
- Law texts: official pages (Justice Laws, Treasury Board, the trade agreements, the Supply Manual, WTO), downloaded by `prepare laws`; the rules page quotes them briefly and links to them.
