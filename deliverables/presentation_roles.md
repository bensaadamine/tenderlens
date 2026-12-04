# TenderLens: who presents what

**The project in one line:** TenderLens reads Canadian public tenders and award notices and gives a federal auditor a short list of contracts where competition may not have been real, with the evidence quoted and each reason tied to its rule of law. It never says "fraud": a person decides.

**The claim:** an assistant that **clears most tenders with quoted evidence** and builds a case file for the few worth a look. Real manipulation signals are rare; that is a finding, not a failure.

For each part: what to present, the numbers to know, the files to read, and the questions you will likely get.

---

## Person 1: the data + Supplier identity agent (M3)

### What to present
1. **The data (CanadaBuys, open data):**
   - **Notices:** one row per tender, 67 columns.
   - **Tender documents:** PDFs (and some Word and Excel files), turned into text.
   - **Award file:** who won each contract.
2. **Our 6 families:** motor vehicles (2510), laboratory equipment (4110), furniture (5610), measuring instruments (4111), valves (4014), lifting equipment (2410).
3. **The gate:** which tenders are read.
   - **Read:** only **awarded** tenders **with documents**.
   - **Recorded, not read:** cancelled, still open, no documents, requests for information or for a supply arrangement (no contract can follow), and **advance contract award notices**.
   - **The download already skips what the gate never reads** (advance notices, cancelled, requests for information or supply arrangement): on our families, 108 tenders and 364 files fewer. Still-open tenders are downloaded: they may be awarded later.
   - **"Award not found" list:** a closed tender with documents but no matching award waits there, for a check by hand.
4. **M3, who won and is it a pattern?**
   - **Depth 1:** find the award; count this buyer's awards in the category and the winner's share.
   - **Depth 2:** only if the winner got 50% or more of at least 3 awards. Then: is it a **recurring supplier** (less than half of its work comes from this buyer) or a **dependent supplier** (half or more)?
   - **The M3 agent (Groq)** decides which spellings of the winner are the same company ("Agilent Technologies" / "Agilent Technologies Canada", "Olympus NDT" became "Evident"). Its tools: `variants`, `decide`, `finish`.
   - **Kept in code:** "same company" needs a **shared postal code with the winner itself**. A joint venture is never the same as one of its partners. All counts are computed by code, never by the model.

### Numbers to know
- CanadaBuys: about **7,000 notices a year**, all categories (31,484 unique since 2022).
- Our 6 families: about **1,000 notices a year**. 20–30% are awarded with documents, so about **5 readable tenders a week**.
- Buyers reuse their solicitation numbers: **12 of 404** tenders had been matched to another purchase's award. So a match needs a **shared title word**.
- Advance contract award notices: **291** of the processed tenders in the 6 families.
- "Award not found": about **585** tenders. Of 584 checked, **453** have no award even loosely matched: probably never published, and 144 closed only since July 2026.
- The award file keeps **one row per contract**, and amendments overwrite old values. So contract value growth after award **cannot be measured**.
- Live knowledge base: **803 audited cases**. Recurring supplier **23**, dependent supplier **4**.

### Files to read
`docs/agents/M3_investigator.md` · `agents/m3_investigator.py` · `agents/m3_agent.py` · `tools/awards.py` (the award file and its indexes) · `pipeline/one_tender.py` (function `gate`) · `docs/DECISIONS.md` (decision 33)

### Likely questions
- **Why only awarded tenders with documents?**
  M2 needs the specification text, and M3 and M4 need the winner. Without both there is nothing to check.
- **Why not advance contract award notices?**
  The supplier was announced in advance and other suppliers could object. Once it's awarded, there is nothing for the auditor to add.
- **Is the "graph" a graph database (Neo4j)?**
  No. It's Python dictionaries (lookup tables) built from the award file (`data/awards.csv`, 107 MB) at the start of each run. It's never saved. At our size a database wasn't needed.
- **Why require a shared postal code for "same company"?**
  Different companies share addresses (office towers, plazas). A wrong merge invents a pattern, so when unsure, the names stay apart.
- **Does a recurring supplier raise an alert?**
  No. It's **context**, shown on the case. It never puts a case in the queue on its own.
- **Can the auditor correct a spelling decision?**
  Yes. Every decision is stored in `knowledge/supplier_spellings.csv`, and a row with `decided_by = auditor` overrules the agent.

---

## Person 3: Split-purchase agent + Rules assistant

### What to present: the split-purchase agent
1. **The rule:** a goods contract may be given without bids only up to **$25,000** (Government Contracts Regulations s. 6). Cutting one need into pieces to stay under it is forbidden (Canadian Free Trade Agreement art. 503).
2. **Why an agent:** two furniture contracts a week apart can be one office fit-out cut in two, or two unrelated orders. A date-and-amount rule can't tell; titles, reference codes, end users and history can. It works **from the award file alone**, so it also covers contracts with no documents.
3. **How it works:**
   - **Rules find the groups:** same buyer, same supplier, non-competitive goods contracts of $25,000 or less each, within 30 days, together over $25,000.
   - **The agent judges each group:** split / separate / unclear. Its tools: `history`, `detail`, `decide`, `finish`.
4. **Kept in code:**
   - "split" needs a **quote found word for word in 2 or more titles of the group**, and specific to them: in fewer than 1 in 10 of the same pair's other contracts. Otherwise it's refused, and a split never backed by a quote ends "unclear".
   - A split goes to **watch, never alert**.

### Numbers to know (split purchases)
- **15 groups** in all goods; almost all office furniture bought by Public Works.
- **Blind labels** (written by a separate agent that saw only the groups): 2 split, 10 separate, 3 unclear.
- **Rules alone:** **10 of 15** as labelled, 3 false splits, 0 missed.
- **Agent, first run:** 9 of the 12 it decided, 2 false splits, 0 missed.
  - It cleared a false split the rules made (MBH: different items on the same day).
  - The quote check stopped 2 more false splits.
- **Its 2 false splits used generic quotes.** "Office Seating" appears in 29% of that pair's other contracts, while the real splits quote a reference code found nowhere else. That's where the 1-in-10 rule comes from.

### What to present: the rules assistant
1. **Role:** answers the auditor's questions ("Can a buyer split a purchase?") **only from the official texts**, with checked quotes. It explains; it never gives legal advice.
2. **The texts:** 9 official texts (Government Contracts Regulations, Treasury Board Directive, Canadian Free Trade Agreement ch. 5, Supply Manual, CUSMA, CETA, WTO GPA, the CITT guide): about **117,000 words, 917 passages**.
3. **How it works (retrieval-augmented generation, RAG):**
   - **Search:** keywords (BM25) + meaning (EmbeddingGemma vectors), fused by Reciprocal Rank Fusion. The 6 best passages go on.
   - **Answer:** Gemma (`gemma4:e4b`, **local through Ollama**: nothing leaves the computer, no quota) answers from those passages only.
   - **Kept in code:** every quote must appear **word for word** in a passage that was shown. Otherwise the answer is refused and the model gets one retry. An answer needs at least one valid citation.

### Numbers to know (rules assistant)
- **Search measured on 15 questions** in an auditor's words (relevant passages fixed before any search was run). The correct passage is among the 6 given to Gemma for:

  | Search mode | Questions found | MRR |
  |---|---|---|
  | keywords | **8 of 15** | 0.25 |
  | meaning | **14 of 15** | 0.70 |
  | hybrid (the default) | **13 of 15** | 0.53 |

- **Planning step removed:** Gemma used to rewrite the question first. It scored 13/15 with or without it, and removing it saves about 6 s per question.

### Files to read
`docs/agents/split_agent.md` · `agents/split_agent.py` · `tests/split_eval.py` · `tests/split_labels.csv` · `docs/agents/rules_agent.md` · `agents/rules_agent.py` · `tools/law_index.py` · `tools/laws.py`

### Likely questions
- **Why does a split only reach "watch", never "alert"?**
  The award file can't show intent. The auditor opens the files and decides.
- **Where does "1 in 10" come from?**
  It was set on these same 15 groups; there is no held-out set. Say so openly: the threshold isn't validated on new data.
- **Is the agent better than the rules?**
  On 15 groups we can't claim a rate. The agent's value is in how it reasons: it cleared a rule's false split, and the code check stops weak quotes. The agent will be re-measured with the new quote rule (`eval splits --agent --redo`).
- **What can't it see?**
  Contracts never published in the award file (many under $25,000 aren't), a split across two suppliers, or one spread over more than 30 days.
- **Why hybrid search if "meaning" scored 14 and hybrid 13?**
  Hybrid keeps exact terms (article numbers, "B3000T") that meaning alone can miss. It was a team choice, and the one-question difference is shown openly.
- **Can it invent a law?**
  It can write a wrong sentence, but it can't cite a quote that isn't in the official text: code checks every quote word for word.
- **What does it miss?**
  "Can the buyer talk with only one bidder before the deadline?" (equal treatment). All three search modes miss it.

---

## Person 4: Notice rules (M1) + Coordinator (M4)

### What to present: M1, the notice rules
1. **Reads only the notice** (one row of the feed), never a document. It's rules, not an agent: the notice says exactly what it says.
2. **The columns it uses:** 10 of the 67.
   - **4 make signals:** publication date, closing date, procurement method, trade agreements.
   - **3 feed the gate:** method + notice type spot advance award notices; status + notice type spot tenders that cannot lead to a contract (cancelled, still open, request for information or supply arrangement).
   - **3 are only displayed:** reference, title, buyer.
3. **Its signals:**
   - **Short bidding window:** the window is compared with **tenders run the same way** (same procurement method), not with a fixed number of days. In **selective tendering** (only pre-qualified suppliers bid), a short window is normal, so it doesn't count.
   - **No trade agreement:** the rule against naming brands doesn't apply.
4. **They are shown on the case and never route it.**
5. **M1 also lends the gate three helpers:** `is_acan` (advance award notice), `no_contract_reason` (cancelled, open, request for information or supply arrangement) and `has_documents`. The download uses the first two.

### What to present: M4, the coordinator
1. **No model of its own.** It gathers what M1, M2 and M3 found, checks every quote, decides **alert / watch / close**, and writes the case.
2. **Three routing rules, on brands found in the documents only:**
   - **Alert:** two brands required without "or equivalent", or a brand that is the **winner's** (under any spelling M3 accepted).
   - **Watch:** one brand.
   - **Close:** everything else. Notice signals and supplier history are shown, never route.
3. **A claim counts only if its source is attached and checked** (the words found in the document, or copied from the notice or the award file).
4. **The winner's other awards mentioning the brand** are shown, never counted. They're context for the auditor: a winner that often sells the brand can mean the specification was written for it, or just that it's a normal dealer.
5. **The queue's order:** alert, watch, close; then more brands first; then newest first.

### Numbers to know
- **Why signals never route:** declared signals alone sent **194 of 200** laboratory (4110) cases to "watch" (they were advance award notices). In furniture, **14 of 14** flagged cases were false; 10 of them were only a short window + no trade agreement (on call-ups under supply arrangements).
- **Fixed check order vs a model choosing the checks** (73 labelled tenders):
  - no checks: **9 flagged, 7 false**;
  - fixed order: **2 flagged, 0 false**;
  - a model choosing: **4 flagged, 2 false**.

  So the order is fixed, in code.
- **Points replaced by three rules:** the **same route on all 906** stored cases.
- **Live knowledge base:** **803 audited cases**, **1 brand finding** (an Axis camera, routed to watch). Notice signals on the cases: no trade agreement **90**, short window **24**.
- **The winner's other awards mentioning the brand:** found **0** in the stored cases, because award titles rarely name brands.
- **Example of M1** (`cb-794-30035090`): bidders had **10 days**, while tenders run the same way ("Competitive - Traditional", 1,587 notices) usually get **21**.

### Rules of law behind the reasons
- Bidding window: Canadian Free Trade Agreement **art. 511**.
- No trade agreement: **art. 504(3)**.
- Brand without equivalent: **art. 509**.
- Split purchases: **art. 503** + Government Contracts Regulations **s. 6**.

All in `tools/laws.py`.

### Files to read
`docs/agents/M1_screener.md` · `agents/m1_screener.py` · `docs/agents/M4_case_builder.md` · `agents/m4_case_builder.py` · `agents/m4_checks.py` · `tools/laws.py`

### Likely questions
- **Why doesn't a short bidding window raise a case?**
  Measured: notice signals alone flooded the queue with false cases (194 of 200), and our first real alert, a brand plus notice signals, was false. So they're shown as context and never route.
- **Why no model in the coordinator?**
  A model choosing the checks was measured worse: 2 false alarms against 0. Routing must be predictable and explainable.
- **Only 1 brand finding in 803 cases: does the system work?**
  Real lock-ins are rare: about **2%** in a random sample of 102 tenders. Clearing most tenders quickly, with the evidence quoted, is the job.
- **Why is the window compared with "tenders run the same way"?**
  Different methods have different normal windows. A selective tender's short window is normal; an open tender's isn't.
- **Does M4 ever say "fraud"?**
  Never. The strongest wording is "the competition on this contract does not appear to have been genuine, for these reasons, at these locations". The auditor decides.
