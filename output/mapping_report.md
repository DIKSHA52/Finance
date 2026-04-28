# COA Mapping Report - 2024-Q4

_Run ID: run_20260428_093845_8cf43695_
_Generated: 2026-04-28T09:38:49.262407_

## Summary

| Metric | Value |
|--------|-------|
| TB rows (raw) | 62 |
| After consolidation | 61 |
| Mapped (exact) | 58 OK |
| Ambiguous (TBD) | 2 REVIEW |
| Unmapped (orphan) | 1 BLOCK |
| Adjustments accepted | 7/10 |
| Adjustments rejected | 3/10 BLOCK |
| FX warnings | 1 |
| Prior period warnings | 1 |

## Known Gaps (Intentionally Deferred)

- Statement assembly (P&L, BS, CF, SOCIE) not implemented — out of scope for this slice
- Multi-entity intercompany elimination requires entity registry — not in scope
- Idempotency: run_id/hash computed and logged but not persisted to a results store
- Gemma 2B is a weak local model — confidence scores indicative only; use frontier model in production
- FX translation arithmetic not implemented — flagged accounts need rates applied downstream

## Blocking Issues

- `DUPLICATE_ACCOUNT_CODE`
- `TB_IMBALANCE`
- `JE-002: DEBIT_CREDIT_BALANCE`
- `JE-005: UNKNOWN_ACCOUNT`
- `JE-008: CIRCULAR_ENTRY`

## Validation Errors

### DUPLICATE_ACCOUNT_CODE
**Action:** SUM_AND_FLAG
> Account 6310 appears 2 times in USD. Will be summed.

### TB_IMBALANCE
**Action:** INVESTIGATE_BEFORE_FINALISING
> TB out of balance by $1242500.00 (USD rows). Likely FX rounding — investigate before finalising.

## Validation Warnings

### MULTI_CURRENCY_ACCOUNT - 1110
> Account 1110 appears in 3 currencies. Will consolidate after FX translation.

### MISSING_FX_RATE - GBP
> GBP missing period_end rate. BS accounts will fall back to period_average with disclosure flag.

### PRIOR_PERIOD_ONLY_ACCOUNT - 6905
> Account 6905 in prior period but not current. Likely renamed or retired.

### CURRENT_PERIOD_NEW_ACCOUNT - 5120
> Account 5120 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6400
> Account 6400 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 4100
> Account 4100 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 7300
> Account 7300 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 8200
> Account 8200 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6410
> Account 6410 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 4110
> Account 4110 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 7310
> Account 7310 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 9999
> Account 9999 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6300
> Account 6300 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 7200
> Account 7200 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 8100
> Account 8100 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6310
> Account 6310 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6200
> Account 6200 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 7100
> Account 7100 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6210
> Account 6210 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6600
> Account 6600 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 4300
> Account 4300 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6220
> Account 6220 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6100
> Account 6100 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6110
> Account 6110 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6500
> Account 6500 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 4200
> Account 4200 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6120
> Account 6120 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 7400
> Account 7400 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 5100
> Account 5100 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6510
> Account 6510 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 6900
> Account 6900 is new this period — opening balance will be zero in comparatives.

### CURRENT_PERIOD_NEW_ACCOUNT - 5110
> Account 5110 is new this period — opening balance will be zero in comparatives.

## Ambiguous Accounts (Human Review Required)

### Account 1150 - Other Current Assets
- **Net Balance:** 78400.00
- **AI Suggestion:** Operating (confidence: 40%)
- **Reasoning:** LLM unavailable (HTTP Error 403: Forbidden). Conservative fallback. Manual review required.
- **Action:** HUMAN_REVIEW

### Account 2170 - Intercompany Payable
- **Net Balance:** -1240000.00
- **AI Suggestion:** Operating (confidence: 40%)
- **Reasoning:** LLM unavailable (HTTP Error 403: Forbidden). Conservative fallback. Manual review required.
- **Action:** HUMAN_REVIEW

## Unmapped (Orphan) Accounts

### Account 9999 - Suspense - Unmapped
- **Net Balance:** 12400.00
- **Reasoning:** Suspense accounts must never be silently mapped. The balance must be investigated by the finance team before statement generation. Hard block applied.
- **Action:** HUMAN_REVIEW

## Adjustment Validation

### JE-001 - Accrue Q4 bonus pool [OK]
- **Date:** 2024-12-31 | **Source:** Finance team — bonus accrual workbook v3

### JE-002 - Reclassify marketing spend wrongly booked to T&E [REJECTED]
- **Date:** 2024-12-28 | **Source:** Controller note 2024-12-28

**DEBIT_CREDIT_BALANCE** (Severity: BLOCKING)
> This journal entry has a $3500.00 gap between debits and credits. Every entry must balance to zero. The finance team must identify which line is incorrect before this can be posted.


### JE-003 - FX revaluation of EUR cash balance to period-end rate [OK]
- **Date:** 2024-12-31 | **Source:** FX reval calc

### JE-004 - Bad debt provision top-up [OK]
- **Date:** 2024-12-31 | **Source:** AR aging review

### JE-005 - Reclass conference travel from old code [REJECTED]
- **Date:** 2024-12-15 | **Source:** AP team

**UNKNOWN_ACCOUNT** (Severity: BLOCKING)
> Line item references account 6315, which does not exist in the Chart of Accounts. This is likely a typo or deprecated account code. Please confirm with the AP team.


### JE-006 - Depreciation catch-up — Q4 [OK]
- **Date:** 2024-12-31 | **Source:** Fixed asset register

### JE-007 - Deferred tax true-up [OK]
- **Date:** 2024-12-31 | **Source:** Tax provision memo

### JE-008 - Intercompany settlement — UK sub [REJECTED]
- **Date:** 2024-12-30 | **Source:** IC reconciliation

**CIRCULAR_ENTRY** (Severity: BLOCKING)
> This entry debits and credits account 2170 for the same amount — a circular transaction with no net effect. The IC team should provide the matching entry from the counterparty entity.


### JE-009 - Accrue legal fees for ongoing litigation [OK]
- **Date:** 2024-12-31 | **Source:** Legal memo dated 2024-12-29

### JE-010 - Reclass long-term debt current portion [OK]
- **Date:** 2024-12-31 | **Source:** Treasury schedule

## Audit Trail

Every decision is traceable. Each mapped account records mapping_method (EXACT_MATCH vs LLM_SUGGESTED), confidence score, and COA node assigned. Rejected adjustments record the exact rule that failed and a plain-English explanation. All monetary values stored as Decimal strings to avoid float precision loss.