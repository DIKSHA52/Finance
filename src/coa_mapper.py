"""
COA Mapper Agent — Slice 1 Prototype
ERP Financial Statement Generation System

This agent takes the messy trial balance and maps every account to the
Chart of Accounts, handling:
  - Exact matches (deterministic)
  - Duplicate account codes (consolidation)
  - Orphan accounts not in COA (LLM-assisted mapping with confidence scores)
  - Ambiguous COA categories (TBD) — escalated to human review
  - Suspense accounts — flagged, never silently passed through
  - FX rate validation — checks fx_rates.csv for missing rates
  - Prior period comparison — detects renamed/retired accounts

Known gaps (intentionally deferred):
  - Statement assembly (P&L, BS, CF, SOCIE) — not in this slice
  - Multi-entity intercompany elimination — requires entity registry
  - Idempotency store — run_id hashing demonstrated but not persisted to DB
  - Gemma 2B is a weak local model — in production use a frontier model

Usage:
  python coa_mapper.py

Outputs (written to ../output/):
  mapping_report.json   — full machine-readable audit trail
  mapping_report.md     — human-readable summary
"""

import json
import datetime
import urllib.request
import hashlib
import os
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from pathlib import Path
from collections import Counter

import pandas as pd

# ── Paths ─────────────────────────────────────────────────────────────────────
DATA   = Path(__file__).parent.parent / "data"
OUTPUT = Path(__file__).parent.parent / "output"
OUTPUT.mkdir(exist_ok=True)

# ── Why Decimal, not float? ───────────────────────────────────────────────────
# float arithmetic is imprecise: 0.1 + 0.2 == 0.30000000000000004 in Python.
# In financial software rounding errors accumulate and break audit checks.
# Decimal gives exact base-10 arithmetic — the standard for money calculations.

CENT = Decimal("0.01")

def to_dec(value) -> Decimal:
    """Convert any numeric value to Decimal safely. Returns Decimal('0') on failure."""
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError):
        return Decimal("0")

# ── Load all five input files ─────────────────────────────────────────────────
tb     = pd.read_csv(DATA / "trial_balance.csv")
coa    = pd.read_csv(DATA / "chart_of_accounts.csv")
fx     = pd.read_csv(DATA / "fx_rates.csv")
pp_tb  = pd.read_csv(DATA / "prior_period_tb.csv")

with open(DATA / "manual_adjustments.json") as f:
    adj_data = json.load(f)

# ── Idempotency fingerprint ───────────────────────────────────────────────────
# In production this run_id would be stored and checked — if the same inputs
# were already processed, we return the cached result instead of rerunning.
# Here we compute and log it so the concept is demonstrated in the audit trail.
run_input_hash = hashlib.md5(
    (tb.to_csv() + coa.to_csv() + fx.to_csv() + json.dumps(adj_data)).encode()
).hexdigest()
run_id = f"run_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{run_input_hash[:8]}"

# ── Groq API helper ───────────────────────────────────────────────────────────
# Groq is a free cloud API — fast inference, no local setup needed.
# Get a free API key at: https://console.groq.com
# Then set it: set GROQ_API_KEY=gsk_your_key_here  (Windows)
#              export GROQ_API_KEY=gsk_your_key_here (Mac/Linux)

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL   = "llama3-70b-8192"   # free, fast, much stronger than Gemma 2B
GROQ_URL     = "https://api.groq.com/openai/v1/chat/completions"

def _call_llm(prompt: str) -> str:
    """
    Calls Groq's API (free tier) and returns text response.
    Uses Llama 3 70B — significantly stronger than local Gemma 2B
    for structured accounting judgment tasks.
    Requires GROQ_API_KEY environment variable to be set.
    """
    if not GROQ_API_KEY:
        raise EnvironmentError(
            "GROQ_API_KEY is not set.\n"
            "Get a free key at https://console.groq.com\n"
            "Then run: set GROQ_API_KEY=gsk_your_key_here"
        )

    payload = json.dumps({
        "model": GROQ_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,   # low temperature = more consistent, less creative
        "max_tokens": 512
    }).encode("utf-8")

    req = urllib.request.Request(
        GROQ_URL,
        data=payload,
        headers={
            "Content-Type":  "application/json",
            "Authorization": f"Bearer {GROQ_API_KEY}"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())
        return data["choices"][0]["message"]["content"]


def _parse_json_from_llm(text: str) -> dict:
    """
    Safely parse JSON from LLM response.
    Strips markdown fences if Gemma adds them despite instructions.
    """
    text = text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1]
        if text.startswith("json"):
            text = text[4:]
    return json.loads(text.strip())


# ── LLM judgment functions ────────────────────────────────────────────────────

def _suggest_cf_category(code: int, name: str, coa_row: dict) -> dict:
    """
    Ask Gemma to classify a TBD cash-flow category.
    Falls back gracefully if LLM is unavailable — pipeline never crashes on AI errors.
    """
    prompt = f"""You are a senior accountant classifying accounts for a cash flow statement.

This account has an ambiguous cash flow category (marked TBD):
- Code: {code}
- Name: {name}
- Account type: {coa_row.get('account_type', 'Unknown')}
- Statement: {coa_row.get('statement', 'Unknown')}
- Normal balance: {coa_row.get('normal_balance', 'Unknown')}

Valid categories: Operating, Investing, Financing, Cash, None

Respond ONLY with valid JSON, no markdown fences, no preamble:
{{
  "suggested_cf_category": "<category>",
  "confidence": <number 0.0 to 1.0>,
  "reasoning": "<one or two sentences>",
  "alternatives": ["<other plausible category>"]
}}"""

    try:
        text = _call_llm(prompt)
        return _parse_json_from_llm(text)
    except Exception as e:
        return {
            "suggested_cf_category": "Operating",
            "confidence": 0.40,
            "reasoning": f"LLM unavailable ({e}). Conservative fallback. Manual review required.",
            "alternatives": ["Investing", "Financing"]
        }


def _suggest_orphan_mapping(code: int, name: str, coa_df: pd.DataFrame) -> dict:
    """
    Ask Gemma to find the best COA match for an account not in the COA.
    Suspense accounts are hard-blocked before reaching this function.
    """
    if code == 9999 or "suspense" in name.lower():
        return {
            "suggested_code": None,
            "suggested_name": None,
            "confidence": 0.0,
            "reasoning": (
                "Suspense accounts must never be silently mapped. "
                "The balance must be investigated by the finance team before statement generation. "
                "Hard block applied."
            )
        }

    coa_reference = "\n".join(
        f"  {int(row['account_code'])} - {row['account_name']} ({row['account_type']}, {row['statement']})"
        for _, row in coa_df[coa_df["account_type"] != "Header"].iterrows()
    )

    prompt = f"""You are a senior accountant mapping an unrecognised trial balance account to a Chart of Accounts.

Unrecognised account:
- Code: {code}
- Name: {name}

Available Chart of Accounts:
{coa_reference}

Respond ONLY with valid JSON, no markdown fences:
{{
  "suggested_code": <integer COA code or null>,
  "suggested_name": "<COA account name or null>",
  "confidence": <number 0.0 to 1.0>,
  "reasoning": "<one or two sentences>"
}}"""

    try:
        text = _call_llm(prompt)
        return _parse_json_from_llm(text)
    except Exception as e:
        return {
            "suggested_code": None,
            "suggested_name": None,
            "confidence": 0.0,
            "reasoning": f"LLM unavailable ({e}). Manual review required."
        }


# ════════════════════════════════════════════════════════════════════════════════
# STEP 1 — Data Validation (deterministic, no LLM)
# ════════════════════════════════════════════════════════════════════════════════

validation_errors   = []
validation_warnings = []

# 1a. Duplicate account codes
dup_codes = tb[tb.duplicated("account_code", keep=False)]["account_code"].unique()
for code in dup_codes:
    rows       = tb[tb["account_code"] == code]
    currencies = rows["currency"].unique()
    if len(currencies) > 1:
        validation_warnings.append({
            "type":         "MULTI_CURRENCY_ACCOUNT",
            "account_code": int(code),
            "currencies":   list(currencies),
            "message":      f"Account {code} appears in {len(currencies)} currencies. Will consolidate after FX translation.",
            "action":       "CONSOLIDATE_AFTER_FX"
        })
    else:
        validation_errors.append({
            "type":         "DUPLICATE_ACCOUNT_CODE",
            "account_code": int(code),
            "row_count":    len(rows),
            "total_debit":  str(to_dec(rows["debit"].sum())),
            "total_credit": str(to_dec(rows["credit"].sum())),
            "message":      f"Account {code} appears {len(rows)} times in {currencies[0]}. Will be summed.",
            "action":       "SUM_AND_FLAG"
        })

# 1b. TB balance check (USD only, pre-FX)
usd_tb    = tb[tb["currency"] == "USD"]
total_dr  = to_dec(usd_tb["debit"].sum())
total_cr  = to_dec(usd_tb["credit"].sum())
imbalance = (total_dr - total_cr).copy_abs()
if imbalance > Decimal("0.01"):
    validation_errors.append({
        "type":         "TB_IMBALANCE",
        "total_debit":  str(total_dr),
        "total_credit": str(total_cr),
        "difference":   str(imbalance),
        "message":      f"TB out of balance by ${imbalance} (USD rows). Likely FX rounding — investigate before finalising.",
        "action":       "INVESTIGATE_BEFORE_FINALISING"
    })

# 1c. FX rate completeness — reads fx_rates.csv
non_usd = [c for c in tb["currency"].unique() if c != "USD"]
for curr in non_usd:
    for rate_type in ["period_end", "period_average"]:
        match = fx[(fx["currency"] == curr) & (fx["rate_type"] == rate_type)]
        if match.empty:
            validation_warnings.append({
                "type":      "MISSING_FX_RATE",
                "currency":  curr,
                "rate_type": rate_type,
                "message":   f"{curr} missing {rate_type} rate. BS accounts will fall back to period_average with disclosure flag.",
                "action":    "FALLBACK_TO_PERIOD_AVERAGE"
            })

# 1d. Prior period comparison — reads prior_period_tb.csv
current_codes = set(tb["account_code"].astype(int).unique())
pp_codes      = set(pp_tb["account_code"].astype(int).unique())

for code in pp_codes - current_codes:
    name = pp_tb[pp_tb["account_code"] == code]["account_name"].values
    validation_warnings.append({
        "type":         "PRIOR_PERIOD_ONLY_ACCOUNT",
        "account_code": code,
        "account_name": str(name[0]) if len(name) else "Unknown",
        "message":      f"Account {code} in prior period but not current. Likely renamed or retired.",
        "action":       "REVIEW_COMPARATIVE"
    })

for code in current_codes - pp_codes:
    name = tb[tb["account_code"] == code]["account_name"].values
    validation_warnings.append({
        "type":         "CURRENT_PERIOD_NEW_ACCOUNT",
        "account_code": code,
        "account_name": str(name[0]) if len(name) else "Unknown",
        "message":      f"Account {code} is new this period — opening balance will be zero in comparatives.",
        "action":       "ZERO_OPENING_BALANCE"
    })


# ════════════════════════════════════════════════════════════════════════════════
# STEP 2 — Consolidate duplicate rows
# ════════════════════════════════════════════════════════════════════════════════

tb_clean = (
    tb.groupby(["account_code", "account_name", "currency"], as_index=False)
    .agg({"debit": "sum", "credit": "sum"})
)


# ════════════════════════════════════════════════════════════════════════════════
# STEP 3 — COA Mapping
# ════════════════════════════════════════════════════════════════════════════════

coa_lookup = coa.set_index("account_code").to_dict("index")
coa_codes  = set(coa["account_code"].astype(int))

mapped    = []
unmapped  = []
ambiguous = []

for _, row in tb_clean.iterrows():
    code = int(row["account_code"])
    net  = to_dec(row["debit"]) - to_dec(row["credit"])

    if code in coa_codes:
        coa_row = coa_lookup[code]
        cf_cat  = str(coa_row.get("cf_category", "")).strip().upper()

        if cf_cat == "TBD":
            suggestion = _suggest_cf_category(code, str(row["account_name"]), coa_row)
            ambiguous.append({
                "account_code":    code,
                "account_name":    str(row["account_name"]),
                "currency":        str(row["currency"]),
                "net_balance":     str(net),
                "statement":       coa_row.get("statement", ""),
                "account_type":    coa_row.get("account_type", ""),
                "issue":           "cf_category is TBD in COA",
                "llm_suggestion":  suggestion,
                "action_required": "HUMAN_REVIEW"
            })
        else:
            mapped.append({
                "account_code":    code,
                "account_name":    str(row["account_name"]),
                "currency":        str(row["currency"]),
                "net_balance":     str(net),
                "statement":       coa_row.get("statement", ""),
                "account_type":    coa_row.get("account_type", ""),
                "parent_code":     coa_row.get("parent_code", ""),
                "cf_category":     coa_row.get("cf_category", ""),
                "normal_balance":  coa_row.get("normal_balance", ""),
                "mapping_method":  "EXACT_MATCH",
                "confidence":      1.0
            })
    else:
        suggestion = _suggest_orphan_mapping(code, str(row["account_name"]), coa)
        unmapped.append({
            "account_code":    code,
            "account_name":    str(row["account_name"]),
            "currency":        str(row["currency"]),
            "net_balance":     str(net),
            "issue":           "Account not found in COA",
            "llm_suggestion":  suggestion.get("suggested_code"),
            "suggested_name":  suggestion.get("suggested_name"),
            "confidence":      suggestion.get("confidence", 0.0),
            "reasoning":       suggestion.get("reasoning", ""),
            "action_required": (
                "AUTO_MAP_WITH_LOG" if suggestion.get("confidence", 0) >= 0.85
                else "HUMAN_REVIEW"
            )
        })


# ════════════════════════════════════════════════════════════════════════════════
# STEP 4 — Adjustment Validation
# ════════════════════════════════════════════════════════════════════════════════

adj_results = []

for entry in adj_data["entries"]:
    total_dr = to_dec(sum(l["debit"]  for l in entry["lines"]))
    total_cr = to_dec(sum(l["credit"] for l in entry["lines"]))
    diff     = (total_dr - total_cr).copy_abs()
    issues   = []

    if diff > Decimal("0.01"):
        issues.append({
            "rule":          "DEBIT_CREDIT_BALANCE",
            "severity":      "BLOCKING",
            "detail":        f"DR={total_dr} CR={total_cr} diff={diff}",
            "plain_english": (
                f"This journal entry has a ${diff} gap between debits and credits. "
                f"Every entry must balance to zero. "
                f"The finance team must identify which line is incorrect before this can be posted."
            )
        })

    for line in entry["lines"]:
        if int(line["account"]) not in coa_codes:
            issues.append({
                "rule":          "UNKNOWN_ACCOUNT",
                "severity":      "BLOCKING",
                "detail":        f"Account {line['account']} not in COA",
                "plain_english": (
                    f"Line item references account {line['account']}, which does not exist in the Chart of Accounts. "
                    f"This is likely a typo or deprecated account code. Please confirm with the AP team."
                )
            })

    accounts = [l["account"] for l in entry["lines"]]
    dupes    = [a for a, c in Counter(accounts).items() if c > 1]
    if dupes:
        issues.append({
            "rule":          "CIRCULAR_ENTRY",
            "severity":      "BLOCKING",
            "detail":        f"Account(s) on both sides: {dupes}",
            "plain_english": (
                f"This entry debits and credits account {dupes[0]} for the same amount — "
                f"a circular transaction with no net effect. "
                f"The IC team should provide the matching entry from the counterparty entity."
            )
        })

    adj_results.append({
        "entry_id":     entry["id"],
        "description":  entry["description"],
        "date":         entry["date"],
        "source":       entry["source"],
        "total_debit":  str(total_dr),
        "total_credit": str(total_cr),
        "status":       "REJECTED" if issues else "ACCEPTED",
        "issues":       issues,
        "lines":        entry["lines"]
    })


# ════════════════════════════════════════════════════════════════════════════════
# STEP 5 — Compile and write report
# ════════════════════════════════════════════════════════════════════════════════

blocking_items = (
    [e["type"] for e in validation_errors]
    + [
        f"{a['entry_id']}: {i['rule']}"
        for a in adj_results if a["status"] == "REJECTED"
        for i in a["issues"]
    ]
)

report = {
    "run_id":       run_id,
    "generated_at": datetime.datetime.now().isoformat(),
    "period":       "2024-Q4",
    "input_hash":   run_input_hash,
    "known_gaps": [
        "Statement assembly (P&L, BS, CF, SOCIE) not implemented — out of scope for this slice",
        "Multi-entity intercompany elimination requires entity registry — not in scope",
        "Idempotency: run_id/hash computed and logged but not persisted to a results store",
        "Gemma 2B is a weak local model — confidence scores indicative only; use frontier model in production",
        "FX translation arithmetic not implemented — flagged accounts need rates applied downstream"
    ],
    "summary": {
        "total_tb_rows":         len(tb),
        "after_consolidation":   len(tb_clean),
        "mapped_accounts":       len(mapped),
        "ambiguous_accounts":    len(ambiguous),
        "unmapped_accounts":     len(unmapped),
        "validation_errors":     len(validation_errors),
        "validation_warnings":   len(validation_warnings),
        "adjustments_total":     len(adj_results),
        "adjustments_accepted":  sum(1 for a in adj_results if a["status"] == "ACCEPTED"),
        "adjustments_rejected":  sum(1 for a in adj_results if a["status"] == "REJECTED"),
        "fx_warnings":           sum(1 for w in validation_warnings if w["type"] == "MISSING_FX_RATE"),
        "prior_period_warnings": sum(1 for w in validation_warnings if "PRIOR_PERIOD" in w["type"]),
        "blocking_items_count":  len(blocking_items),
    },
    "validation_errors":     validation_errors,
    "validation_warnings":   validation_warnings,
    "mapped_accounts":       mapped,
    "ambiguous_accounts":    ambiguous,
    "unmapped_accounts":     unmapped,
    "adjustment_validation": adj_results,
    "audit_trail": {
        "description": (
            "Every decision is traceable. Each mapped account records mapping_method "
            "(EXACT_MATCH vs LLM_SUGGESTED), confidence score, and COA node assigned. "
            "Rejected adjustments record the exact rule that failed and a plain-English explanation. "
            "All monetary values stored as Decimal strings to avoid float precision loss."
        ),
        "blocking_items": blocking_items
    }
}

class FinancialEncoder(json.JSONEncoder):
    """Custom JSON encoder that handles Decimal and numpy int64 types."""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return str(obj)
        import numpy as np
        if isinstance(obj, (np.integer,)):
            return int(obj)
        if isinstance(obj, (np.floating,)):
            return float(obj)
        return super().default(obj)

with open(OUTPUT / "mapping_report.json", "w", encoding="utf-8") as f:
    json.dump(report, f, indent=2, cls=FinancialEncoder)


def write_md_report(report: dict, path: Path) -> None:
    s     = report["summary"]
    lines = []

    lines.append("# COA Mapping Report - 2024-Q4\n")
    lines.append(f"_Run ID: {report['run_id']}_")
    lines.append(f"_Generated: {report['generated_at']}_\n")

    lines.append("## Summary\n")
    lines.append("| Metric | Value |")
    lines.append("|--------|-------|")
    lines.append(f"| TB rows (raw) | {s['total_tb_rows']} |")
    lines.append(f"| After consolidation | {s['after_consolidation']} |")
    lines.append(f"| Mapped (exact) | {s['mapped_accounts']} OK |")
    lines.append(f"| Ambiguous (TBD) | {s['ambiguous_accounts']} REVIEW |")
    lines.append(f"| Unmapped (orphan) | {s['unmapped_accounts']} BLOCK |")
    lines.append(f"| Adjustments accepted | {s['adjustments_accepted']}/{s['adjustments_total']} |")
    lines.append(f"| Adjustments rejected | {s['adjustments_rejected']}/{s['adjustments_total']} BLOCK |")
    lines.append(f"| FX warnings | {s['fx_warnings']} |")
    lines.append(f"| Prior period warnings | {s['prior_period_warnings']} |\n")

    lines.append("## Known Gaps (Intentionally Deferred)\n")
    for gap in report["known_gaps"]:
        lines.append(f"- {gap}")
    lines.append("")

    lines.append("## Blocking Issues\n")
    if report["audit_trail"]["blocking_items"]:
        for item in report["audit_trail"]["blocking_items"]:
            lines.append(f"- `{item}`")
    else:
        lines.append("_None_")
    lines.append("")

    lines.append("## Validation Errors\n")
    for e in report["validation_errors"]:
        lines.append(f"### {e['type']}")
        lines.append(f"**Action:** {e['action']}")
        lines.append(f"> {e['message']}\n")

    lines.append("## Validation Warnings\n")
    for w in report["validation_warnings"]:
        label = w.get("account_code", w.get("currency", ""))
        lines.append(f"### {w['type']} - {label}")
        lines.append(f"> {w['message']}\n")

    lines.append("## Ambiguous Accounts (Human Review Required)\n")
    for a in report["ambiguous_accounts"]:
        sugg = a["llm_suggestion"]
        conf = sugg.get("confidence", 0)
        lines.append(f"### Account {a['account_code']} - {a['account_name']}")
        lines.append(f"- **Net Balance:** {a['net_balance']}")
        lines.append(f"- **AI Suggestion:** {sugg.get('suggested_cf_category')} (confidence: {conf:.0%})")
        lines.append(f"- **Reasoning:** {sugg.get('reasoning')}")
        lines.append(f"- **Action:** {a['action_required']}\n")

    lines.append("## Unmapped (Orphan) Accounts\n")
    for u in report["unmapped_accounts"]:
        lines.append(f"### Account {u['account_code']} - {u['account_name']}")
        lines.append(f"- **Net Balance:** {u['net_balance']}")
        if u["llm_suggestion"]:
            lines.append(f"- **AI Suggestion:** -> {u['llm_suggestion']} ({u['suggested_name']}) confidence: {u['confidence']:.0%}")
        lines.append(f"- **Reasoning:** {u['reasoning']}")
        lines.append(f"- **Action:** {u['action_required']}\n")

    lines.append("## Adjustment Validation\n")
    for a in report["adjustment_validation"]:
        icon = "OK" if a["status"] == "ACCEPTED" else "REJECTED"
        lines.append(f"### {a['entry_id']} - {a['description']} [{icon}]")
        lines.append(f"- **Date:** {a['date']} | **Source:** {a['source']}")
        for issue in a["issues"]:
            lines.append(f"\n**{issue['rule']}** (Severity: {issue['severity']})")
            lines.append(f"> {issue['plain_english']}\n")
        lines.append("")

    lines.append("## Audit Trail\n")
    lines.append(report["audit_trail"]["description"])

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


write_md_report(report, OUTPUT / "mapping_report.md")

print("\n" + "=" * 60)
print("COA MAPPER - RUN COMPLETE")
print("=" * 60)
s = report["summary"]
print(f"  Run ID:                 {run_id}")
print(f"  TB rows (raw):          {s['total_tb_rows']}")
print(f"  After consolidation:    {s['after_consolidation']}")
print(f"  Mapped (exact):         {s['mapped_accounts']} OK")
print(f"  Ambiguous:              {s['ambiguous_accounts']} (human review needed)")
print(f"  Unmapped:               {s['unmapped_accounts']} (blocking)")
print(f"  FX warnings:            {s['fx_warnings']}")
print(f"  Prior period warnings:  {s['prior_period_warnings']}")
print(f"  Adjustments accepted:   {s['adjustments_accepted']}/{s['adjustments_total']}")
print(f"  Adjustments rejected:   {s['adjustments_rejected']}/{s['adjustments_total']}")
print(f"\n  Blocking items: {s['blocking_items_count']}")
for item in report["audit_trail"]["blocking_items"]:
    print(f"    -> {item}")
print(f"\nOutputs written to: {OUTPUT}")
print("  mapping_report.json")
print("  mapping_report.md")
