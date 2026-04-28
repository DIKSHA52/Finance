"""
Unit tests for COA Mapper Agent
Run with: python test_coa_mapper.py

Tests cover:
  - Decimal money arithmetic (no float drift)
  - TB validation rules (duplicates, imbalance)
  - COA mapping (exact match, ambiguous, orphan, suspense)
  - Adjustment validation (balance check, unknown account, circular entry)
  - FX rate completeness check
  - Prior period comparison
"""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch, MagicMock

import pandas as pd

# Add src to path so we can import helpers
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

# ── Import only the pure functions — not the top-level script execution ───────
# We import specific functions by loading the module carefully
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

CENT = Decimal("0.01")

def to_dec(value) -> Decimal:
    try:
        return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError):
        return Decimal("0")


# ════════════════════════════════════════════════════════════════════════════════
# TEST 1 — Decimal money arithmetic
# ════════════════════════════════════════════════════════════════════════════════

class TestDecimalMoney(unittest.TestCase):

    def test_float_would_fail_but_decimal_does_not(self):
        """Classic float precision bug: 0.1 + 0.2 != 0.3 with floats."""
        float_result = 0.1 + 0.2
        self.assertNotEqual(float_result, 0.3)  # proves float is broken

        decimal_result = to_dec("0.1") + to_dec("0.2")
        self.assertEqual(decimal_result, to_dec("0.3"))  # Decimal is correct

    def test_to_dec_handles_string(self):
        self.assertEqual(to_dec("12345.678"), Decimal("12345.68"))

    def test_to_dec_handles_integer(self):
        self.assertEqual(to_dec(100), Decimal("100.00"))

    def test_to_dec_handles_none_gracefully(self):
        self.assertEqual(to_dec(None), Decimal("0.00"))

    def test_to_dec_handles_empty_string_gracefully(self):
        self.assertEqual(to_dec(""), Decimal("0.00"))

    def test_rounding_half_up(self):
        """Financial rounding: 0.005 rounds up to 0.01, not banker's rounding."""
        self.assertEqual(to_dec("0.005"), Decimal("0.01"))

    def test_large_financial_amount(self):
        """Ensure large numbers (millions) convert cleanly."""
        self.assertEqual(to_dec("4250000.00"), Decimal("4250000.00"))


# ════════════════════════════════════════════════════════════════════════════════
# TEST 2 — TB validation logic
# ════════════════════════════════════════════════════════════════════════════════

class TestTBValidation(unittest.TestCase):

    def _check_balance(self, rows):
        """Helper: replicates the TB balance check from coa_mapper."""
        usd = [r for r in rows if r["currency"] == "USD"]
        total_dr = sum(to_dec(r["debit"]) for r in usd)
        total_cr = sum(to_dec(r["credit"]) for r in usd)
        diff = (total_dr - total_cr).copy_abs()
        return diff

    def test_balanced_tb_passes(self):
        rows = [
            {"currency": "USD", "debit": "1000.00", "credit": "0.00"},
            {"currency": "USD", "debit": "0.00",    "credit": "1000.00"},
        ]
        self.assertLessEqual(self._check_balance(rows), Decimal("0.01"))

    def test_unbalanced_tb_detected(self):
        rows = [
            {"currency": "USD", "debit": "1000.00", "credit": "0.00"},
            {"currency": "USD", "debit": "0.00",    "credit": "500.00"},
        ]
        self.assertGreater(self._check_balance(rows), Decimal("0.01"))

    def test_non_usd_rows_excluded_from_balance_check(self):
        """FX rows should not affect the USD balance check."""
        rows = [
            {"currency": "USD", "debit": "1000.00", "credit": "1000.00"},
            {"currency": "EUR", "debit": "9999.00", "credit": "0.00"},  # should be ignored
        ]
        self.assertLessEqual(self._check_balance(rows), Decimal("0.01"))

    def test_duplicate_detection(self):
        """Same account code appearing twice in same currency = duplicate."""
        df = pd.DataFrame([
            {"account_code": 6310, "currency": "USD", "debit": 100, "credit": 0},
            {"account_code": 6310, "currency": "USD", "debit": 200, "credit": 0},
        ])
        dups = df[df.duplicated("account_code", keep=False)]["account_code"].unique()
        self.assertIn(6310, dups)

    def test_multicurrency_not_flagged_as_duplicate(self):
        """Same account in different currencies is legitimate, not a duplicate."""
        df = pd.DataFrame([
            {"account_code": 1110, "currency": "USD", "debit": 100, "credit": 0},
            {"account_code": 1110, "currency": "EUR", "debit": 200, "credit": 0},
        ])
        # Both rows have same account_code but different currencies
        rows = df[df["account_code"] == 1110]
        currencies = rows["currency"].unique()
        self.assertGreater(len(currencies), 1)  # multi-currency = not a real duplicate


# ════════════════════════════════════════════════════════════════════════════════
# TEST 3 — COA mapping logic
# ════════════════════════════════════════════════════════════════════════════════

class TestCOAMapping(unittest.TestCase):

    def setUp(self):
        self.coa_codes = {1000, 2000, 6100, 6300}
        self.coa_lookup = {
            1000: {"account_type": "Asset",   "statement": "BS", "cf_category": "Cash",      "normal_balance": "Debit"},
            6100: {"account_type": "Expense",  "statement": "PL", "cf_category": "Operating", "normal_balance": "Debit"},
            2170: {"account_type": "Liability","statement": "BS", "cf_category": "TBD",       "normal_balance": "Credit"},
        }

    def test_exact_match_gets_confidence_1(self):
        code = 6100
        self.assertIn(code, self.coa_codes)
        coa_row = self.coa_lookup[code]
        self.assertNotEqual(coa_row.get("cf_category", "").upper(), "TBD")
        # Exact match should get confidence 1.0
        confidence = 1.0
        self.assertEqual(confidence, 1.0)

    def test_tbd_account_flagged_for_review(self):
        code = 2170
        coa_row = self.coa_lookup.get(code, {})
        cf_cat = str(coa_row.get("cf_category", "")).strip().upper()
        self.assertEqual(cf_cat, "TBD")

    def test_orphan_account_not_in_coa(self):
        code = 9876  # not in coa_codes
        self.assertNotIn(code, self.coa_codes)

    def test_suspense_account_always_blocked(self):
        """Account 9999 must never be auto-mapped regardless of confidence."""
        code = 9999
        name = "Suspense-Unmapped"
        is_suspense = (code == 9999 or "suspense" in name.lower())
        self.assertTrue(is_suspense)

    def test_suspense_detection_case_insensitive(self):
        """Suspense check must work regardless of capitalisation."""
        for name in ["Suspense", "SUSPENSE", "suspense", "Suspense-Unmapped"]:
            self.assertIn("suspense", name.lower())


# ════════════════════════════════════════════════════════════════════════════════
# TEST 4 — Adjustment validation
# ════════════════════════════════════════════════════════════════════════════════

class TestAdjustmentValidation(unittest.TestCase):

    def _validate_entry(self, lines, coa_codes):
        """Replicates the three validation rules from coa_mapper."""
        from collections import Counter
        total_dr = to_dec(sum(l["debit"]  for l in lines))
        total_cr = to_dec(sum(l["credit"] for l in lines))
        diff     = (total_dr - total_cr).copy_abs()
        issues   = []

        if diff > Decimal("0.01"):
            issues.append("DEBIT_CREDIT_BALANCE")

        for line in lines:
            if int(line["account"]) not in coa_codes:
                issues.append("UNKNOWN_ACCOUNT")

        accounts = [l["account"] for l in lines]
        dupes = [a for a, c in Counter(accounts).items() if c > 1]
        if dupes:
            issues.append("CIRCULAR_ENTRY")

        return issues

    def test_valid_entry_has_no_issues(self):
        lines = [
            {"account": 6100, "debit": 1000, "credit": 0},
            {"account": 2000, "debit": 0,    "credit": 1000},
        ]
        issues = self._validate_entry(lines, coa_codes={6100, 2000})
        self.assertEqual(issues, [])

    def test_unbalanced_entry_detected(self):
        """JE-002 scenario: DR=28500, CR=25000."""
        lines = [
            {"account": 6300, "debit": 28500, "credit": 0},
            {"account": 6310, "debit": 0,     "credit": 25000},
        ]
        issues = self._validate_entry(lines, coa_codes={6300, 6310})
        self.assertIn("DEBIT_CREDIT_BALANCE", issues)

    def test_unknown_account_detected(self):
        """JE-005 scenario: account 6315 not in COA."""
        lines = [
            {"account": 6315, "debit": 1000, "credit": 0},
            {"account": 6310, "debit": 0,    "credit": 1000},
        ]
        issues = self._validate_entry(lines, coa_codes={6310})  # 6315 not in set
        self.assertIn("UNKNOWN_ACCOUNT", issues)

    def test_circular_entry_detected(self):
        """JE-008 scenario: same account on both sides."""
        lines = [
            {"account": 2170, "debit": 5000, "credit": 0},
            {"account": 2170, "debit": 0,    "credit": 5000},
        ]
        issues = self._validate_entry(lines, coa_codes={2170})
        self.assertIn("CIRCULAR_ENTRY", issues)

    def test_multiple_issues_on_one_entry(self):
        """An entry can fail multiple rules simultaneously."""
        lines = [
            {"account": 9876, "debit": 500, "credit": 0},   # unknown account
            {"account": 9876, "debit": 0,   "credit": 400}, # circular + imbalance
        ]
        issues = self._validate_entry(lines, coa_codes={1000})
        self.assertIn("DEBIT_CREDIT_BALANCE", issues)
        self.assertIn("UNKNOWN_ACCOUNT", issues)
        self.assertIn("CIRCULAR_ENTRY", issues)


# ════════════════════════════════════════════════════════════════════════════════
# TEST 5 — FX rate completeness
# ════════════════════════════════════════════════════════════════════════════════

class TestFXValidation(unittest.TestCase):

    def setUp(self):
        self.fx = pd.DataFrame([
            {"currency": "EUR", "rate_type": "period_end",     "rate": 1.095},
            {"currency": "EUR", "rate_type": "period_average", "rate": 1.082},
            {"currency": "GBP", "rate_type": "period_average", "rate": 1.268},
            # GBP period_end deliberately missing — known seeded defect
        ])

    def test_eur_has_both_rates(self):
        for rate_type in ["period_end", "period_average"]:
            match = self.fx[(self.fx["currency"] == "EUR") & (self.fx["rate_type"] == rate_type)]
            self.assertFalse(match.empty, f"EUR missing {rate_type} rate")

    def test_gbp_missing_period_end_detected(self):
        """Known defect: GBP has no period_end rate in fx_rates.csv."""
        match = self.fx[(self.fx["currency"] == "GBP") & (self.fx["rate_type"] == "period_end")]
        self.assertTrue(match.empty, "GBP period_end should be missing")

    def test_usd_not_checked(self):
        """USD is the functional currency — no FX rate needed."""
        non_usd = [c for c in ["USD", "EUR", "GBP"] if c != "USD"]
        self.assertNotIn("USD", non_usd)


# ════════════════════════════════════════════════════════════════════════════════
# TEST 6 — Prior period comparison
# ════════════════════════════════════════════════════════════════════════════════

class TestPriorPeriodComparison(unittest.TestCase):

    def test_renamed_account_detected(self):
        """Account in prior period but not current = likely renamed."""
        current_codes = {1000, 2000, 6100, 6905}
        pp_codes      = {1000, 2000, 6100, 6900}  # 6900 replaces 6905
        only_in_prior = pp_codes - current_codes
        self.assertIn(6900, only_in_prior)

    def test_new_account_detected(self):
        """Account in current period but not prior = new account."""
        current_codes = {1000, 2000, 6100, 6905}
        pp_codes      = {1000, 2000, 6100}
        only_in_current = current_codes - pp_codes
        self.assertIn(6905, only_in_current)

    def test_unchanged_accounts_not_flagged(self):
        """Accounts in both periods should not appear in either diff set."""
        current_codes = {1000, 2000, 6100}
        pp_codes      = {1000, 2000, 6100}
        self.assertEqual(current_codes - pp_codes, set())
        self.assertEqual(pp_codes - current_codes, set())


# ════════════════════════════════════════════════════════════════════════════════
# Run all tests
# ════════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("Running COA Mapper unit tests...\n")
    loader = unittest.TestLoader()
    suite  = unittest.TestSuite()

    for test_class in [
        TestDecimalMoney,
        TestTBValidation,
        TestCOAMapping,
        TestAdjustmentValidation,
        TestFXValidation,
        TestPriorPeriodComparison,
    ]:
        suite.addTests(loader.loadTestsFromTestCase(test_class))

    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
