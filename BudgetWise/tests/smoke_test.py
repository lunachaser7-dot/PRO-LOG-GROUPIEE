"""Smoke tests for the BudgetWise SWI-Prolog advisory bridge.

Runs the ledger rules through every available backend tier:
  1. pyswip embedded SWI-Prolog
  2. swipl CLI subprocess
  3. Python mirror (fallback)

Usage:
    python -m unittest tests.smoke_test -v
or:
    python tests/smoke_test.py
"""
import importlib
import os
import sys
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

# Keep the test run away from the real user database.
os.environ["BUDGETWISE_DB"] = os.path.join(tempfile.gettempdir(), "budgetwise_smoke.db")


def sample_agg():
    return {
        "total_income": 5350.0,
        "total_expense": 2155.89,
        "category_totals": {
            "Housing": 1450.0,
            "Food & Groceries": 165.40,
            "Utilities": 142.00,
            "Dining": 84.50,
            "Transport": 95.00,
            "Entertainment": 48.99,
            "Healthcare": 60.00,
        },
        "budgets": {"Housing": 1500.0, "Dining": 250.0, "Entertainment": 150.0, "Utilities": 180.0},
        "goals": [
            {"name": "Emergency Fund (6 Months)", "current_amount": 8200.0,
             "target_amount": 10000.0, "deadline": "2027-06-01", "months_left": 7},
            {"name": "New Workstation Laptop", "current_amount": 1150.0,
             "target_amount": 1800.0, "deadline": "2027-03-01", "months_left": 3},
            {"name": "Overdue Travel Reserve", "current_amount": 100.0,
             "target_amount": 900.0, "deadline": "2026-10-01", "months_left": 0},
        ],
        "essential": 1912.40,
        "discretionary": 133.49,
        "fixed_bills": 1735.99,
        "income_sources": [
            {"name": "Monthly Salary Deposit", "amount": 4500.0},
            {"name": "Freelance Web Project", "amount": 850.0},
        ],
        "capacity": 3194.11,
    }


def load_server(backend):
    os.environ["BW_PROLOG_BACKEND"] = backend
    import server
    importlib.reload(server)
    return server


class BridgeTierTests(unittest.TestCase):
    COMMON_TITLES = {
        "Healthy Savings Rate",
        "Approaching Cap",
        "Balanced 50/30/20 Envelope",
        "Goal Milestone",
        "Multiple Income Streams",
        "Category Spending Dominance",
        "Goal Deadline Passed",
    }

    def _check_tier(self, server, expected_backend):
        agg = sample_agg()
        advice, backend_used = server.evaluate_advice(agg)
        self.assertIn(backend_used, (expected_backend, "mirror"),
                      f"tier {expected_backend} fell back to {backend_used}")
        titles = {a["title"] for a in advice}
        missing = self.COMMON_TITLES - titles
        self.assertFalse(missing, f"missing advice titles on {backend_used}: {missing}")
        for item in advice:
            self.assertTrue(item.get("rule"), f"missing rule clause for {item['title']}")
        metrics = server.run_metrics(agg)
        self.assertAlmostEqual(metrics["savings_rate"], 59.70, places=1)
        self.assertAlmostEqual(metrics["net_surplus"], 3194.11, places=1)
        return advice, metrics

    def test_pyswip_tier(self):
        server = load_server("pyswip")
        if not server.PROLOG_AVAILABLE:
            self.skipTest("pyswip/SWI-Prolog native runtime not installed")
        self._check_tier(server, "pyswip")

    def test_cli_tier(self):
        server = load_server("cli")
        if not server._swipl_bin:
            self.skipTest("swipl executable not on PATH")
        advice, _ = self._check_tier(server, "swipl-cli")
        engines = {a["engine"] for a in advice}
        self.assertTrue(any("swipl" in e for e in engines), engines)

    def test_mirror_tier(self):
        server = load_server("mirror")
        advice, metrics = self._check_tier(server, "mirror")
        self.assertTrue(all("mirror" in a["engine"] for a in advice))
        self.assertEqual(metrics["_backend"], "mirror")

    def test_whitelisted_queries(self):
        server = load_server("mirror")
        agg = sample_agg()
        envelope = server.run_query("envelope", agg)
        self.assertEqual(envelope["backend"], "mirror")
        self.assertTrue(envelope["bindings"])
        reqs = server.run_query("goal_requirement", agg)
        self.assertGreaterEqual(len(reqs["bindings"]), 2)
        unknown = server.run_query("nonexistent_predicate", agg)
        self.assertIsNone(unknown)

    def test_rules_file_loads_in_swipl(self):
        """rules.pl must consult without syntax errors under the CLI runtime."""
        server = load_server("cli")
        if not server._swipl_bin:
            self.skipTest("swipl executable not on PATH")
        facts = server._facts(sample_agg())
        out = server._cli_run(facts, mode="evaluate")
        self.assertGreater(len(out["advice"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
