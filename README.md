# ERP Financial Statement Generation — COA Mapper Prototype

AI Agentic Engineer take-home assignment submission.

## What This Is

A working prototype of the **COA Mapper slice** — the first and most critical agent in the pipeline that transforms messy ERP trial balance data into audit-ready financial statements.

The mapper handles:
- Exact account-to-COA matching (deterministic)
- Duplicate account code detection and consolidation
- Ambiguous COA categories (TBD) with AI-assisted suggestions and confidence scores
- Orphan accounts not in COA — hard block on suspense, high-confidence auto-map for others
- Manual adjustment validation (debit=credit, unknown accounts, circular IC entries)
- FX rate completeness check against fx_rates.csv
- Prior period account comparison against prior_period_tb.csv
- Plain-English rejection explanations for every failed adjustment

## Setup & Run

**Requirements:** Python 3.8+, pandas

```bash
pip install pandas
```

### Step 1 — Get a free Groq API key
1. Go to https://console.groq.com and sign up (free)
2. Click **API Keys** -> **Create API Key**
3. Copy the key (starts with `gsk_...`)

### Step 2 — Set the API key

**Windows (VS Code terminal):**
```bash
set GROQ_API_KEY=gsk_your_key_here
```

**Mac/Linux:**
```bash
export GROQ_API_KEY=gsk_your_key_here
```

### Step 3 — Run the mapper
```bash
cd src
python coa_mapper.py
```

### Run the tests (no API key needed)
```bash
cd src
python test_coa_mapper.py
```

## Project Structure

```
erp-agent/
├── src/
│   ├── coa_mapper.py             # Main prototype
│   └── test_coa_mapper.py        # 28 unit tests
├── data/                         # Input files (from assignment bundle)
│   ├── trial_balance.csv
│   ├── chart_of_accounts.csv
│   ├── manual_adjustments.json
│   ├── prior_period_tb.csv
│   └── fx_rates.csv
├── output/                       # Generated on run
│   ├── mapping_report.json
│   └── mapping_report.md
├── ARCHITECTURE.md               # Main architecture document
├── REFLECTION.md                 # One-page reflection
└── README.md                     # This file
```

## AI Tool Used

This prototype uses **Groq API with Llama 3 70B** — a free cloud API with no local setup required. AI is used in exactly two places:
1. **Ambiguous COA categories** — when cf_category is TBD, the model suggests a classification with confidence score and reasoning
2. **Rejection explanations** — when a journal entry fails validation, the model generates plain-English explanations for the finance team

Everything else is deterministic Python — no AI involved.

## Defects Found in Mock Data

| # | Defect | How Handled |
|---|---|---|
| 1 | Account 6310 duplicated in USD | Summed and flagged |
| 2 | Account 1110 multi-currency (USD/EUR/GBP) | Flagged for FX translation |
| 3 | Account 9999 Suspense with $12,400 balance | Hard block |
| 4 | TB out of balance by $1.24M (USD rows) | Warning — likely pre-FX |
| 5 | Accounts 1150, 2170 have TBD cf_category | AI suggestion + human review |
| 6 | COA header node 1290 has no children | Warning logged |
| 7 | JE-002 unbalanced (DR $28.5K != CR $25K) | Rejected with explanation |
| 8 | JE-005 references account 6315 (not in COA) | Rejected with explanation |
| 9 | JE-008 circular IC entry | Rejected with explanation |
| 10 | GBP missing period-end FX rate | Warning — fallback to period-average |
| 11 | Prior period account renamed | Flagged for review |
