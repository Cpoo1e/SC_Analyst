"""Optional doublet scoring, cell-ID alignment and removal invariants."""

import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.contracts import DoubletSettings, RunRequest, Thresholds, validate_code
from sc_analyst.doublets import attach_doublets, score_doublets
from sc_analyst.qc import build_policy
from sc_analyst.science import FilterContext, calculate_metrics
from sc_analyst.storage import write_json


class DoubletTests(unittest.TestCase):
    """Distinguish scoring from removal and retain explicit unassessed states."""

    def setUp(self) -> None:
        """Store reordered doublet scores with one unresolved cell and two groups."""
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.run = Path(temporary.name)
        (self.run / "doublets").mkdir()
        self.data = ad.AnnData(sparse.csr_matrix([[1., 0.], [0., 5.], [2., 0.], [0., 0.]]), obs=pd.DataFrame({"sample": ["a", "a", "b", "b"]}, index=["001", "002", "003", "004"]))
        self.cells, _, self.metrics = calculate_metrics(self.data, "MT-")
        pd.DataFrame({"cell_id": ["004", "002", "001", "003"], "doublet_group": ["b", "a", "a", "b"], "doublet_score": ["", 0.8, 0.1, 0.2]}).to_csv(self.run / "doublets" / "cells.tsv", sep="\t", index=False)
        write_json(self.run / "doublets" / "summary.json", {"method": "Scanpy Scrublet", "batch_key": "sample", "expected_rate": 0.05,
            "groups": {"a": {"input_cells": 2, "scored_cells": 2, "auto_threshold": 0.5, "warnings": []},
                       "b": {"input_cells": 2, "scored_cells": 1, "auto_threshold": None, "warnings": ["No automatic threshold."]}}})

    def test_off_needs_no_scores_and_score_only_does_not_filter(self) -> None:
        """Keep optional analysis disabled by default and preserve counts in score-only mode."""
        original, report = attach_doublets(self.run / "missing", self.cells, DoubletSettings())
        self.assertEqual(report["mode"], "off")
        self.assertNotIn("doublet_score", original)
        request = RunRequest(input_path="counts.csv", doublets=DoubletSettings(mode="score"))
        cells, _ = attach_doublets(self.run, self.cells, request.doublets)
        code, _ = build_policy(request, self.metrics, cells)
        plan = validate_code(code, ["a", "b"], request.thresholds, False)
        context = FilterContext(plan, self.data, cells)
        self.assertTrue(context.cell_mask.all())
        np.testing.assert_array_equal(context.data.X.toarray(), self.data.X.toarray())

    def test_removal_precedes_gene_prevalence_and_keeps_unassessed_cells(self) -> None:
        """Remove only positive saved calls before counting retained-cell gene prevalence."""
        request = RunRequest(input_path="counts.csv", thresholds=Thresholds(min_cells_per_gene=1), doublets=DoubletSettings(mode="remove", threshold=0.5))
        cells, report = attach_doublets(self.run, self.cells, request.doublets)
        code, policy = build_policy(request, self.metrics, cells)
        plan = validate_code(code, ["a", "b"], request.thresholds, False)
        context = FilterContext(plan, self.data, cells, True)
        np.testing.assert_array_equal(context.cell_mask, [True, False, True, True])
        np.testing.assert_array_equal(context.gene_mask, [True, False])
        self.assertEqual(context.cells.loc["002", "exclusion_reason"], "doublet;")
        self.assertEqual(cells.loc["004", "doublet_status"], "unassessed")
        self.assertTrue(np.isnan(cells.loc["004", "doublet_score"]))
        self.assertEqual(report["groups"]["b"]["unassessed_cells"], 1)
        self.assertTrue(report["requires_review"])
        self.assertFalse(policy["no_filters_selected"])

    def test_threshold_changes_reuse_scores_and_unknown_calls_remain_explicit(self) -> None:
        """Resolve new boundaries from existing scores without rerunning Scrublet."""
        cells, _ = attach_doublets(self.run, self.cells, DoubletSettings(mode="remove"))
        self.assertEqual(cells.loc["003", "doublet_status"], "no_threshold")
        cells, _ = attach_doublets(self.run, self.cells, DoubletSettings(mode="remove", threshold=0.8))
        self.assertFalse(cells["predicted_doublet"].any())
        with self.assertRaisesRegex(ValueError, "do not match"):
            attach_doublets(self.run, self.cells, DoubletSettings(mode="score", expected_rate=0.1))

    def test_scoring_is_per_library_and_preserves_input(self) -> None:
        """Call the maintained Scrublet wrapper once per capture with reproducible settings."""
        matrix = sparse.csr_matrix(np.arange(80, dtype=float).reshape(8, 10) + 1)
        data = ad.AnnData(matrix, obs=pd.DataFrame({"library": ["capture_a"] * 4 + ["capture_b"] * 4}, index=[f"{index:03d}" for index in range(8)]))
        original = data.X.copy()

        def fake_scrublet(subset: ad.AnnData, **arguments: object) -> None:
            """Return controlled library scores without running the external algorithm."""
            self.assertEqual(subset.n_obs, 4)
            self.assertEqual(arguments["random_state"], 0)
            self.assertEqual(arguments["expected_doublet_rate"], 0.07)
            self.assertEqual(arguments["threshold"], 0.0)
            warnings.warn("A preprocessing warning.", RuntimeWarning)
            subset.obs["doublet_score"] = [0.1, 0.2, 0.3, 0.9]
            subset.uns["scrublet"] = {"doublet_scores_sim": np.array([0.1, 0.2, 0.8, 0.9])}

        with patch("scanpy.pp.scrublet", side_effect=fake_scrublet) as scoring, patch("skimage.filters.threshold_minimum", return_value=0.5):
            scores, report = score_doublets(data, DoubletSettings(mode="score", batch_key="library", expected_rate=0.07))
        self.assertEqual(scoring.call_count, 2)
        self.assertEqual(set(report["groups"]), {"capture_a", "capture_b"})
        self.assertEqual(int(scores["doublet_score"].notna().sum()), 8)
        self.assertEqual(report["scoring_call_threshold"], 0.0)
        self.assertTrue(all(entry["warnings"] == ["A preprocessing warning."] for entry in report["groups"].values()))
        np.testing.assert_array_equal(data.X.toarray(), original.toarray())
        self.assertNotIn("doublet_score", data.obs)
        with self.assertRaisesRegex(ValueError, "absent"):
            score_doublets(data, DoubletSettings(mode="score", batch_key="missing"))

    def test_invalid_settings_and_sample_overrides_are_rejected(self) -> None:
        """Reject malformed rates, noninteger gene thresholds and unknown sample names."""
        for arguments in ({"expected_rate": 0.0}, {"threshold": float("nan")}, {"threshold": 1.0}, {"mode": "guess"}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                DoubletSettings(**arguments)
        with self.assertRaises(ValueError):
            RunRequest(input_path="counts.csv", sample_overrides={"a": {"min_genes": 1.5}})
        with self.assertRaisesRegex(ValueError, "samples in"):
            build_policy(RunRequest(input_path="counts.csv", sample_overrides={"unknown": {"min_counts": 5.0}}), self.metrics, self.cells)

    def test_real_scrublet_scores_sparse_counts_without_modifying_input(self) -> None:
        """Exercise actual Scanpy imports, Numba compilation and scoring on raw counts."""
        generator = np.random.default_rng(42)
        means = generator.lognormal(-0.5, 1.0, size=(1, 600))
        rates = np.repeat(means, 120, axis=0)
        rates[:60, :100] *= 8
        rates[60:, 100:200] *= 8
        rates *= generator.uniform(0.5, 2.0, size=(120, 1))
        counts = generator.poisson(rates).astype(float)
        counts[-10:] += counts[:10]
        data = ad.AnnData(sparse.csr_matrix(counts),
                         obs=pd.DataFrame({"sample": ["capture_1"] * 120}, index=[f"{index:04d}" for index in range(120)]))
        scores, report = score_doublets(data, DoubletSettings(mode="score"))
        self.assertEqual(report["groups"]["capture_1"]["scored_cells"], 120, report["groups"]["capture_1"]["warnings"])
        self.assertTrue(np.isfinite(scores["doublet_score"]).all())
        self.assertTrue(scores["doublet_score"].between(0, 1).all())
        self.assertEqual(list(scores.index), list(data.obs_names))
        np.testing.assert_array_equal(data.X.toarray(), counts)
        self.assertNotIn("doublet_score", data.obs)
        self.assertNotIn("invalid value encountered in scalar divide", report["groups"]["capture_1"]["warnings"])

    def test_placeholder_threshold_avoids_unused_zero_over_zero_rate(self) -> None:
        """Prevent the real Scrublet rate warning without changing computed scores."""
        from scanpy.preprocessing._scrublet.core import Scrublet

        scrublet = Scrublet(sparse.csr_matrix(np.ones((4, 3), dtype=int)))
        scrublet.doublet_scores_obs_ = np.array([0.1, 0.2, 0.3, 0.4])
        scrublet.doublet_scores_sim_ = np.array([0.05, 0.15, 0.6, 0.8])
        scrublet.doublet_errors_obs_ = np.full(4, 0.01)
        original = scrublet.doublet_scores_obs_.copy()
        with warnings.catch_warnings(record=True) as previous:
            warnings.simplefilter("always")
            scrublet.call_doublets(threshold=1.0, verbose=False)
        self.assertTrue(any("invalid value encountered in scalar divide" in str(item.message) for item in previous))
        with warnings.catch_warnings(record=True) as current:
            warnings.simplefilter("always")
            scrublet.call_doublets(threshold=0.0, verbose=False)
        self.assertEqual(current, [])
        self.assertEqual(scrublet.overall_doublet_rate_, 1.0)
        np.testing.assert_array_equal(scrublet.doublet_scores_obs_, original)
