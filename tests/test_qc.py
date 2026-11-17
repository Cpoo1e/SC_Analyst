"""Regression coverage for explicit QC rules without model inference."""

import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from sc_analyst.contracts import QC_ENGINE_VERSION, RunRequest, Thresholds, validate_code
from sc_analyst.qc import build_policy
from sc_analyst.reporting import threshold_rows


class QCRuleTests(unittest.TestCase):
    """Protect reproducible rules, per-sample measurements and conservative abstention."""

    def setUp(self) -> None:
        """Create two samples with different count scales and nonzero MAD."""
        self.cells = pd.DataFrame({"sample": ["a"] * 5 + ["b"] * 5, "n_genes": [10, 20, 30, 40, 50, 100, 200, 300, 400, 500], "total_counts": [10, 20, 30, 40, 50, 100, 200, 300, 400, 500], "pct_mt": [1, 2, 3, 4, 5] * 2})
        self.summary = {"samples": {"a": {}, "b": {}}, "mt_genes": 1}

    def test_defaults_do_not_filter_or_contact_a_model(self) -> None:
        """Keep every unspecified bound disabled even when legacy model metadata exists."""
        request = RunRequest(input_path="counts.csv", model="unavailable-model")
        with patch("sc_analyst.llm.ollama", side_effect=AssertionError("QC must not call a model")):
            code, policy = build_policy(request, self.summary, self.cells)
        plan = validate_code(code, ["a", "b"], request.thresholds, True)
        self.assertTrue(all(value is None for values in plan["samples"].values() for value in values.values()))
        self.assertIsNone(plan["min_cells"])
        self.assertEqual(policy["engine"], QC_ENGINE_VERSION)
        self.assertIsNone(policy["model"])
        self.assertTrue(policy["no_filters_selected"])
        self.assertFalse(policy["requires_review"])

    def test_adaptive_bounds_are_per_sample_and_reproducible(self) -> None:
        """Measure independent sample medians and MADs without sharing thresholds."""
        request = RunRequest(input_path="counts.csv", adaptive=["min_genes", "max_genes"], mad_multiplier=1.0, mad_transform="identity")
        code, policy = build_policy(request, self.summary, self.cells)
        plan = validate_code(code, ["a", "b"], request.thresholds, True)
        self.assertEqual((plan["samples"]["a"]["min_genes"], plan["samples"]["a"]["max_genes"]), (20, 40))
        self.assertEqual((plan["samples"]["b"]["min_genes"], plan["samples"]["b"]["max_genes"]), (200, 400))
        self.assertEqual(build_policy(request, self.summary, self.cells), (code, policy))
        rows = threshold_rows(plan, request.model_dump(), policy, self.cells)
        rule = next(row for row in rows if row["sample"] == "a" and row["parameter"] == "min_genes")
        self.assertEqual(rule["source"], "Adaptive MAD")
        self.assertEqual(rule["failed_cells"], 1)
        self.assertEqual([fact["statistic"] for fact in rule["evidence"]], ["median", "unscaled_mad", "adaptive_bound"])

    def test_log_bounds_preserve_fixed_and_disabled_settings(self) -> None:
        """Back-transform counts while leaving fixed bounds and gene prevalence untouched."""
        request = RunRequest(input_path="counts.csv", adaptive=["min_counts"], thresholds=Thresholds(max_counts=1000.0, min_cells_per_gene=2), disabled=["max_pct_mt"], mad_multiplier=1.0)
        code, policy = build_policy(request, self.summary, self.cells)
        plan = validate_code(code, ["a", "b"], request.thresholds, True, request.disabled)
        measured = np.log1p(self.cells.loc[self.cells["sample"].eq("a"), "total_counts"].to_numpy())
        expected = float(np.expm1(np.median(measured) - np.median(np.abs(measured - np.median(measured)))))
        self.assertAlmostEqual(plan["samples"]["a"]["min_counts"], expected)
        self.assertEqual(plan["samples"]["a"]["max_counts"], 1000.0)
        self.assertIsNone(plan["samples"]["a"]["max_pct_mt"])
        self.assertEqual(plan["min_cells"], 2)
        self.assertIn("log1p", next(item["rationale"] for item in policy["rationales"] if item["parameter"] == "min_counts"))

    def test_zero_mad_and_missing_mitochondrial_metrics_require_review(self) -> None:
        """Leave unsupported adaptive bounds unset and explain each reason."""
        self.cells["n_genes"] = 5
        request = RunRequest(input_path="counts.csv", adaptive=["min_genes", "max_pct_mt"])
        code, policy = build_policy(request, {**self.summary, "mt_genes": 0}, self.cells)
        self.assertTrue(policy["requires_review"])
        self.assertTrue(policy["no_filters_selected"])
        self.assertEqual(len(policy["warnings"]), 4)
        self.assertIn("zero MAD", " ".join(policy["warnings"]))
        plan = validate_code(code, ["a", "b"], request.thresholds, False)
        self.assertIsNone(plan["samples"]["a"]["max_pct_mt"])

    def test_adaptive_modes_cannot_override_explicit_settings(self) -> None:
        """Reject overlapping modes and contradictory resulting bounds."""
        for changes in ({"adaptive": ["min_genes"], "disabled": ["min_genes"]}, {"adaptive": ["min_genes"], "thresholds": {"min_genes": 3}}, {"adaptive": ["min_genes", "min_genes"]}, {"mad_multiplier": float("inf")}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                RunRequest(input_path="counts.csv", **changes)
        request = RunRequest(input_path="counts.csv", adaptive=["min_genes"], thresholds=Thresholds(max_genes=1), mad_transform="identity", mad_multiplier=1.0)
        with self.assertRaisesRegex(ValueError, "Minimum threshold"):
            build_policy(request, self.summary, self.cells)

    def test_gene_rounding_and_percentage_units_remain_valid(self) -> None:
        """Round integer gene bounds outward and cap mitochondrial percentage at 100."""
        self.cells["n_genes"] = [1, 2, 3, 4, 5] * 2
        request = RunRequest(input_path="counts.csv", adaptive=["min_genes", "max_genes", "max_pct_mt"], mad_transform="identity", mad_multiplier=1.5)
        code, _ = build_policy(request, self.summary, self.cells)
        values = validate_code(code, ["a", "b"], request.thresholds, True)["samples"]["a"]
        self.assertEqual((values["min_genes"], values["max_genes"]), (1, 5))
        request = request.model_copy(update={"mad_multiplier": 100.0})
        code, _ = build_policy(request, self.summary, self.cells)
        self.assertEqual(validate_code(code, ["a", "b"], request.thresholds, True)["samples"]["a"]["max_pct_mt"], 100.0)
