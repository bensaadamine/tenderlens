"""
WHERE EVERYTHING IS - every file the system reads or writes, in one place.
Paths are relative to the repository root (tenderlens.py runs from there).

    data/        what we download, and the text we extract from it
    knowledge/   what the system keeps between runs: the knowledge bases,
                 the auditor's verdicts, the agents' decisions, the caches
                 of model answers, the logs
    results/     what we show: measurements and demo runs

None of the three is in git (see .gitignore).
"""

import os

DATA, KNOWLEDGE, RESULTS = "data", "knowledge", "results"

# ------------------------------------------------------------------ data/
TENDERS = os.path.join(DATA, "tenders.csv")          # CanadaBuys notices
AWARDS = os.path.join(DATA, "awards.csv")            # CanadaBuys award notices
PREVIOUS = os.path.join(DATA, "previous")            # the files they replaced
SCOPE = os.path.join(DATA, "selected_unspsc4.json")  # families in scope
CATEGORY_COUNTS = os.path.join(DATA, "category_counts.json")
DOCS = os.path.join(DATA, "docs")                    # tender documents
DOCS_MANIFEST = os.path.join(DATA, "docs_manifest.csv")
TEXT = os.path.join(DATA, "text")                    # their text
LAW_PAGES = os.path.join(DATA, "laws")               # official law pages
LAW_TEXT = os.path.join(DATA, "law_text")            # their text

# ------------------------------------------------------------- knowledge/
KB = os.path.join(KNOWLEDGE, "kb")                   # one folder per family
SPLIT_VERDICTS = os.path.join(KNOWLEDGE, "splits", "verdicts.csv")
SUPPLIER_SPELLINGS = os.path.join(KNOWLEDGE, "supplier_spellings.csv")
CACHE = os.path.join(KNOWLEDGE, "cache")
LLM_CACHE = os.path.join(CACHE, "llm_answers.json")         # Groq
LOCAL_LLM_CACHE = os.path.join(CACHE, "local_answers.json")  # Gemma
EMBEDDINGS = os.path.join(CACHE, "law_embeddings.json")
BRAND_CACHE = os.path.join(CACHE, "wikidata_brands.json")
LOGS = os.path.join(KNOWLEDGE, "logs")
LLM_USAGE = os.path.join(LOGS, "llm_usage.csv")      # every model call
LLM_ERRORS = os.path.join(LOGS, "llm_errors.csv")    # every failed call
JOBS = os.path.join(LOGS, "jobs")                    # commands started from the page

# --------------------------------------------------------------- results/
DEMO = os.path.join(RESULTS, "demo")                 # rules vs agents
M2_EVAL = os.path.join(RESULTS, "m2_eval")           # spec auditor vs labels
LAW_EVAL = os.path.join(RESULTS, "law_eval")         # law search vs questions
SPLIT_RUNS = os.path.join(RESULTS, "splits")         # split-purchase runs
STUDY = os.path.join(RESULTS, "feasibility_study")   # deliverables/crispdm
DOCLING = os.path.join(RESULTS, "docling")           # tests/docling_probe
