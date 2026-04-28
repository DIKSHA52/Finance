# Architecture: ERP-Driven Financial Statement Generation

**Candidate Submission — AI Agentic Engineer Take-Home**

---

## 1. Problem Decomposition

"Generate financial statements" decomposes into six distinct sub-problems with fundamentally different reliability requirements. Treating them as one problem is the primary failure mode in naive architectures.

| Sub-Problem                  | LLM Required?                  | Failure Tolerance                        | Reason                                                               |
| ---------------------------- | ------------------------------ | ---------------------------------------- | -------------------------------------------------------------------- |
| Data Validation              | No — deterministic rules       | Zero — must catch everything             | Debits ≠ credits, duplicates, missing rates                          |
| COA Mapping                  | Yes — for ambiguous cases      | Low — bad mappings cascade everywhere    | Accounts have inconsistent naming across ERPs                        |
| Adjustment Processing        | Hybrid                         | Low — invalid entries corrupt statements | Validation is deterministic; rejection explanations benefit from LLM |
| FX Translation               | No — arithmetic                | Zero                                     | Rate lookup × balance                                                |
| Statement Assembly           | No — deterministic aggregation | Zero                                     | Summing mapped accounts by category                                  |
| Reconciliation & Audit Trail | Hybrid                         | Zero                                     | Structure is deterministic; explanations benefit from LLM            |

**First design principle:** Use LLMs only where judgment is required, and validate their outputs with deterministic checks.

---

## 2. Agent Topology

I chose a **thin orchestrator with four specialized sub-agents**, not a single monolithic agent and not a 12-agent swarm.

```
┌─────────────────────────────────────────┐
│              ORCHESTRATOR               │
│  - Manages state machine                │
│  - Routes between agents                │
│  - Enforces blocking gate logic         │
│  - Never calls LLM directly             │
└──────┬──────────┬──────────┬────────────┘
       │          │          │
       ▼          ▼          ▼
┌──────────┐ ┌─────────┐ ┌──────────────┐
│VALIDATOR │ │  COA    │ │  ADJUSTMENT  │
│ AGENT    │ │ MAPPER  │ │  AGENT       │
│          │ │  AGENT  │ │              │
│Deterministic│LLM for │ │Deterministic │
│rules only│ │ambiguous│ │validation +  │
│          │ │accounts │ │LLM rejections│
└──────────┘ └─────────┘ └──────────────┘
                              │
                              ▼
                    ┌─────────────────┐
                    │  STATEMENT      │
                    │  BUILDER AGENT  │
                    │                 │
                    │  Pure Python    │
                    │  arithmetic     │
                    │  No LLM         │
                    └─────────────────┘
```

**Why not a single agent?**
A single agent mixing arithmetic and LLM reasoning makes it impossible to audit which decisions came from deterministic logic vs model inference. When an auditor asks "why is this number wrong?", you need to trace it to a specific decision point — not a black-box conversation.

**Why not more agents?**
A 12-agent swarm for this problem is over-engineering. Statement assembly is pure arithmetic. FX translation is one multiplication. These don't need agents — they need functions.

**The gate logic is critical:** The orchestrator enforces that each stage cannot proceed if the previous stage has blocking errors. A TB with an unresolved suspense balance (account 9999) should never reach statement generation.

---

## 3. What the AI Actually Earns Its Keep Doing

The AI does not touch arithmetic. It earns its keep in exactly three places:

### 3a. Ambiguous COA Mapping

When an account's name doesn't cleanly match a COA node, or when it matches multiple nodes, the LLM is given:

- The account name and code
- The full COA as context
- The account type and normal balance
- Examples of how similar accounts were mapped

It returns a **structured response** with:

- `suggested_coa_code`: the recommended mapping
- `confidence`: 0.0–1.0
- `reasoning`: plain-English explanation
- `alternatives`: other plausible mappings if confidence < 0.85

Outputs above 0.85 confidence are auto-mapped with the decision logged. Below 0.85, they're escalated to the human review queue. The LLM never touches balances — only names.

### 3b. Rejection Explanations for Invalid Adjustments

When a journal entry fails a deterministic rule (e.g. debit ≠ credit), the LLM converts the technical error into a plain-English explanation suitable for the finance team:

> _"This journal entry has a $3,500 gap between debits and credits. Every journal entry must balance to zero. The debit to Marketing (6300) is $28,500 but the credit to T&E (6310) is only $25,000. Please confirm whether the debit amount is correct or whether there's a missing credit line."_

This is more valuable than a raw error code and is the kind of judgment that would otherwise require a senior accountant's time.

### 3c. Prior-Period Account Reconciliation

When comparing current-period TB to prior-period TB, account names sometimes change (e.g. "Sundry Operating Expenses" in prior period → "Other Operating Expenses" in current period). The LLM identifies likely renames vs. genuine new/retired accounts, with human escalation for low-confidence cases.

---

## 4. Handling Production Failure Modes

### 4a. Hallucinated Account Mappings

**Problem:** LLM confidently maps "Office Supplies—Misc" to COGS when it should be OpEx.
**Solution:**

- All LLM mappings are validated against COA structure post-generation (a hallucinated code that doesn't exist in COA is caught immediately)
- Confidence scores below 0.85 require human approval before proceeding
- Every LLM-generated mapping is tagged `mapping_method: LLM_SUGGESTED` in the audit trail, permanently distinguishing it from exact matches
- The statement builder cross-checks that mapped BS accounts sum to zero (Assets = Liabilities + Equity) — any hallucination that breaks this invariant is caught

### 4b. Debits ≠ Credits After Adjustments

**Problem:** A bad adjustment is applied and the TB goes out of balance.
**Solution:**

- The Adjustment Agent validates debit/credit balance **before** the adjustment is applied to the TB
- After application, the Validator Agent re-checks the full TB balance
- Both checks must pass; the adjustment is atomic (either fully applied or fully rejected, never partial)

### 4c. Account Fits No COA Node

**Problem:** Account 9999 (Suspense—Unmapped) has a $12,400 balance.
**Solution:** Hard rule — suspense accounts are **never** silently mapped. The system:

1. Identifies the account as unmapped
2. Checks if the balance is material (it is — $12,400 on a ~$70M TB)
3. Adds it to the blocking issues list
4. Refuses to generate statements until the finance team resolves it
5. Logs this decision with timestamp in the audit trail

### 4d. FX Gaps

**Problem:** GBP has no period-end rate in fx_rates.csv.
**Solution:**

- Rate lookup is deterministic — missing rates are detected in validation, not discovered during translation
- Default behavior (absent clarification from Q3 above): fall back to period-average rate, flag all affected line items with `fx_approximation: true`, and include a disclosure note in the statement footer
- The fallback policy is configurable per entity — some clients may require a hard block

### 4e. Circular Intercompany Entries

**Problem:** JE-008 debits and credits account 2170 for the same amount — a no-op that loops on itself.
**Solution:**

- Deterministic rule: if any account code appears on both the debit and credit side of the same journal entry, the entry is rejected
- The LLM generates the rejection explanation (see 3b above)
- The entry is excluded from statement generation
- The audit trail records the rejection with the entry ID, date, and source so the IC team can investigate

---

## 5. Validation and Self-Correction Loop

```
INPUT DATA
    │
    ▼
[GATE 1] Validator Agent
    ├── TB balance check (DR = CR within rounding tolerance)
    ├── Duplicate account code detection
    ├── Orphan account detection (in TB, not in COA)
    ├── FX rate completeness check
    └── If BLOCKING errors → halt, return error report
         If WARNINGS only → continue, flag in output
    │
    ▼
[GATE 2] COA Mapper Agent
    ├── Exact match (deterministic)
    ├── LLM mapping for ambiguous/orphan accounts
    ├── Confidence threshold check (< 0.85 → human queue)
    └── Post-mapping: verify all accounts have a home
    │
    ▼
[GATE 3] Adjustment Agent
    ├── Per-entry: debit = credit check (hard rule)
    ├── Per-entry: all accounts exist in COA (hard rule)
    ├── Per-entry: circular entry detection (hard rule)
    ├── LLM: generate plain-English rejection explanations
    └── Apply only ACCEPTED entries to TB
    │
    ▼
[GATE 4] FX Translation
    ├── Apply period-end rates to BS accounts
    ├── Apply period-average rates to PL accounts
    ├── Flag any approximations (missing rates)
    └── Recheck TB balance post-translation
    │
    ▼
[GATE 5] Statement Builder
    ├── Aggregate mapped accounts into statement lines
    ├── Verify BS: Assets = Liabilities + Equity
    ├── Verify PL: Net Income matches RE movement on BS
    └── If cross-statement checks fail → halt, do not return partial output
    │
    ▼
OUTPUT: Four statements + full audit trail
```

**The system never returns partial output.** If Gate 5 fails, the user receives an error report with the specific check that failed, not a partially-generated balance sheet.

---

## 6. Audit Trail Design

Every cell on every statement traces back to source rows. The audit trail is a JSON document alongside each statement, not an afterthought.

**Structure:**

```json
{
  "cell": "Balance Sheet > Current Assets > Cash and Cash Equivalents",
  "value": 4873150.0,
  "sources": [
    {
      "tb_row": { "account_code": 1110, "currency": "USD", "debit": 4250000.0 },
      "mapping": { "method": "EXACT_MATCH", "confidence": 1.0 },
      "fx_applied": null
    },
    {
      "tb_row": { "account_code": 1110, "currency": "EUR", "debit": 825400.0 },
      "mapping": { "method": "EXACT_MATCH", "confidence": 1.0 },
      "fx_applied": {
        "rate": 1.095,
        "rate_type": "period_end",
        "translated": 904063.0
      }
    },
    {
      "adjustment": "JE-003",
      "description": "FX revaluation of EUR cash balance",
      "amount": 11200.0
    }
  ],
  "cross_checks": ["BS_ASSETS_BALANCED"]
}
```

An auditor can take any number on any statement and run `trace(cell_id)` to get the full derivation chain.

---

## 7. Defects Found in Mock Data

The following issues were identified in the provided inputs (beyond those explicitly listed in the assignment):

| #   | File                    | Issue                                                               | Type                        | Impact                                                  |
| --- | ----------------------- | ------------------------------------------------------------------- | --------------------------- | ------------------------------------------------------- |
| 1   | trial_balance.csv       | Account 6310 appears twice in USD (rows 46, 47)                     | Duplicate same-currency     | Will be summed — flag for finance review                |
| 2   | trial_balance.csv       | Account 1110 appears 3× in USD/EUR/GBP                              | Multi-currency (legitimate) | Requires FX translation before consolidation            |
| 3   | trial_balance.csv       | Account 9999 (Suspense—Unmapped) has $12,400 balance                | Orphan account              | Hard block on statement generation                      |
| 4   | trial_balance.csv       | TB out of balance by $1,242,500 (USD-only rows)                     | Imbalance                   | Likely FX rounding on multi-currency rows — investigate |
| 5   | chart_of_accounts.csv   | Accounts 1150, 2170 have `cf_category = TBD`                        | Ambiguous category          | Escalated to human review                               |
| 6   | chart_of_accounts.csv   | Header node 1290 has no children mapped                             | Empty node                  | Orphaned node in hierarchy                              |
| 7   | manual_adjustments.json | JE-002: DR=$28,500, CR=$25,000 (diff=$3,500)                        | Unbalanced entry            | Rejected — blocking                                     |
| 8   | manual_adjustments.json | JE-005: references account 6315, not in COA                         | Unknown account             | Rejected — blocking                                     |
| 9   | manual_adjustments.json | JE-008: account 2170 on both DR and CR sides                        | Circular IC entry           | Rejected — blocking                                     |
| 10  | fx_rates.csv            | GBP has no `period_end` rate                                        | Missing FX rate             | Falls back to period-average with disclosure            |
| 11  | prior_period_tb.csv     | Account 6905 (Sundry Operating Expenses) absent from current period | Renamed account             | Maps to 6900 (Other Operating Expenses) — LLM-assisted  |

---

## 8. Technology Choices

| Component       | Choice                                                                                   | Rationale                                                                  |
| --------------- | ---------------------------------------------------------------------------------------- | -------------------------------------------------------------------------- |
| Orchestrator    | Python state machine                                                                     | Deterministic, auditable, no LLM cost for routing                          |
| LLM calls       | Claude (Anthropic API)                                                                   | Structured output via tool use; low hallucination rate on accounting tasks |
| Data processing | pandas                                                                                   | Industry standard for tabular financial data                               |
| Output format   | JSON + Markdown                                                                          | JSON for downstream systems; Markdown for human review                     |
| Prompt strategy | System prompt encodes COA as structured context; few-shot examples for mapping decisions | Reduces ambiguity, improves consistency across runs                        |

---
