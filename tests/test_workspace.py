"""Exact selections, linked QC distributions and read-only draft previews."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.api import qc_workspace
from sc_analyst.contracts import QC_ENGINE_VERSION, RunRequest, Thresholds, WorkspaceRequest
from sc_analyst.qc import build_policy
from sc_analyst.science import calculate_metrics, execute_filters
from sc_analyst.storage import read_json, write_json
from sc_analyst.workspace import polygon_mask, sample_comparison, workspace_population, workspace_view


class WorkspaceTests(unittest.TestCase):
    """Keep display approximation separate from exact scientific calculations."""

    def setUp(self) -> None:
        """Write a small two-sample count matrix with exact IDs and shared symbols."""
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.run = Path(temporary.name)
        for stage in ("import", "metrics"):
            (self.run / stage).mkdir()
        self.data = ad.AnnData(sparse.csr_matrix([[0., 4., 0., 0.], [0., 0., 10., 0.], [0., 3., 1., 0.], [0., 0., 8., 0.]]),
            obs=pd.DataFrame({"sample": ["a", "a", "b", "b"], "condition": ["control", "control", "treated", "treated"], "cell_type": ["T", "Mono", "T", "Mono"]}, index=["001", "002", "003", "004"]),
            var=pd.DataFrame({"gene_symbols": ["MT-A", "DUP", "DUP", "ZERO"]}, index=["g01", "g02", "g03", "g04"]))
        self.data.obs_names.name = "cell_id"
        self.data.var_names.name = "gene_id"
        self.data.write_h5ad(self.run / "import" / "counts.h5ad")
        self.cells, genes, metrics = calculate_metrics(self.data, "MT-")
        self.cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        write_json(self.run / "metrics" / "summary.json", metrics)
        self.settings = RunRequest(input_path="counts.h5ad", thresholds=Thresholds(min_counts=5))
        write_json(self.run / "run.json", {"request": self.settings.model_dump(), "completed": ["import", "metrics"], "qc_engine_version": QC_ENGINE_VERSION})
        self.selection = WorkspaceRequest(x="total_counts", y="n_genes", log_x=False, polygon=[(0., 0.), (5., 0.), (5., 3.), (0., 3.)])

    def test_selection_is_exact_for_sampled_and_density_displays(self) -> None:
        """Count all matching cells even when only one point is sent to the browser."""
        with patch("sc_analyst.workspace.POINT_LIMIT", 1):
            points = workspace_view(self.run, self.selection.model_copy(update={"display": "points"}))
            tiles = workspace_view(self.run, self.selection.model_copy(update={"display": "density"}))
        self.assertTrue(points["sampled"])
        self.assertEqual(len(points["points"]), 1)
        for view in (points, tiles):
            self.assertEqual(view["summary"]["selected_cells"], 2)
            self.assertEqual(view["summary"]["selected_percent"], 50)
            self.assertEqual(view["summary"]["selected_excluded"], 2)
            self.assertEqual(view["summary"]["medians"]["total_counts"], 4)
        self.assertEqual(sum(tile["cells"] for tile in tiles["tiles"]), 4)
        self.assertEqual(sum(tile["selected"] for tile in tiles["tiles"]), 2)
        zoom = workspace_view(self.run, self.selection.model_copy(update={"viewport": (0., 5., 0., 3.)}))
        self.assertEqual(zoom["visible_cells"], 2)
        self.assertEqual(zoom["summary"], points["summary"])
        self.assertEqual(zoom["distribution"], points["distribution"])

    def test_rule_selection_and_unique_failures_use_full_population(self) -> None:
        """Link rule highlighting and distributions without changing the filtering policy."""
        draft = self.settings.model_copy(update={"thresholds": Thresholds(min_counts=5, min_genes=2)})
        request = WorkspaceRequest(settings=draft, rule="min_counts", rule_only=True, display="density")
        view = workspace_view(self.run, request)
        self.assertTrue(view["selection_active"])
        self.assertEqual(view["summary"]["selected_cells"], 1)
        rule = next(item for item in view["summary"]["rules"] if item["rule"] == "min_counts")
        self.assertEqual((rule["scope_cells"], rule["unique_cells"]), (2, 1))
        self.assertEqual(view["summary"]["scope_retained"], 0)
        self.assertEqual(sum(tile["selected"] for tile in view["tiles"]), 1)
        metric = view["distribution"]
        self.assertEqual(metric["selected"]["n"], 1)
        self.assertEqual(sum(metric["before"]["histogram"]["counts"]), 4)
        self.assertEqual(sum(metric["after"]["histogram"]["counts"]), 0)
        self.assertEqual(sum(metric["selected"]["histogram"]["counts"]), 1)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            workspace_view(self.run, WorkspaceRequest(rule="doublet"))

    def test_distribution_matches_shared_axis_and_sample_scope(self) -> None:
        """Bin every scoped cell on the selected axis without changing raw metrics."""
        original = (self.run / "metrics" / "cells.tsv").read_bytes()
        for name in ("total_counts", "n_genes", "pct_mt", "pct_ribo", "pct_hb"):
            for logged in (False, True):
                with self.subTest(metric=name, log=logged):
                    request = WorkspaceRequest(x=name, log_x=logged, sample="a", cell_id="001")
                    view = workspace_view(self.run, request)
                    metric = view["distribution"]
                    values = self.cells.loc[self.cells["sample"].eq("a"), name].to_numpy(dtype=float)
                    expected = np.log10(values + 1) if logged else values
                    self.assertEqual((metric["metric"], metric["log"]), (name, logged))
                    self.assertAlmostEqual(metric["before"]["quantiles"]["median"], float(np.median(expected)))
                    self.assertEqual(sum(metric["before"]["histogram"]["counts"]), 2)
                    self.assertEqual(sum(metric["after"]["histogram"]["counts"]), 1)
                    self.assertEqual(sum(metric["selected"]["histogram"]["counts"]), 1)
                    self.assertEqual(metric["before"]["histogram"]["edges"], metric["after"]["histogram"]["edges"])
                    self.assertEqual(metric["before"]["histogram"]["edges"], metric["selected"]["histogram"]["edges"])
        self.assertEqual((self.run / "metrics" / "cells.tsv").read_bytes(), original)

    def test_metadata_comparisons_use_saved_retention_and_exact_cell_ids(self) -> None:
        """Compare supplied conditions without substituting unsaved draft thresholds."""
        pending = sample_comparison(self.run, "metadata__condition", "")
        self.assertFalse(pending["filtered"])
        self.assertTrue(all(row["retained"] is None for row in pending["rows"]))
        (self.run / "preview").mkdir()
        saved = self.cells.copy()
        saved["retained"] = [True, False, True, False]
        saved.iloc[::-1].to_csv(self.run / "preview" / "cells.tsv", sep="\t")
        manifest = read_json(self.run / "run.json")
        manifest["completed"].append("preview")
        write_json(self.run / "run.json", manifest)
        compared = sample_comparison(self.run, "metadata__condition", "")
        self.assertEqual(compared["total_groups"], 2)
        self.assertEqual([row["label"] for row in compared["rows"]], ["control", "treated"])
        self.assertEqual([row["retained"] for row in compared["rows"]], [1, 1])
        self.assertEqual([row["median_counts"] for row in compared["rows"]], [7, 6])
        with self.assertRaisesRegex(ValueError, "supplied metadata"):
            sample_comparison(self.run, "missing", "")

    def test_draft_matches_filtering_and_preserves_saved_artifacts(self) -> None:
        """Use identical per-sample rules in the live preview and eventual export path."""
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in self.run.rglob("*") if path.is_file()}
        draft = self.settings.model_copy(update={"sample_overrides": {"a": {"min_counts": None, "max_counts": 7.0}}})
        selection = self.selection.model_copy(update={"settings": draft})
        population = workspace_population(self.run, selection)
        code, _ = build_policy(draft, population["metrics"], self.cells)
        actual = execute_filters(code, self.data, self.cells)
        np.testing.assert_array_equal(population["keep"], actual.cell_mask)
        np.testing.assert_array_equal(population["keep"], [True, False, False, True])
        for path, expected in before.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected)
        self.assertEqual(set(before), {path for path in self.run.rglob("*") if path.is_file()})

    def test_click_identity_annotations_and_gene_colours(self) -> None:
        """Preserve zero-prefixed cell IDs and include zero expression in tile means."""
        clicked = workspace_view(self.run, WorkspaceRequest(cell_id="001"))
        self.assertEqual(clicked["summary"]["selected_cells"], 1)
        self.assertEqual(clicked["summary"]["samples"], [{"sample": "a", "cells": 1}])
        self.assertIn("metadata__condition", clicked["annotations"])
        gene = workspace_view(self.run, WorkspaceRequest(color="gene", gene_id="g02", display="density"))
        self.assertEqual(sum(tile["cells"] * tile["value"] for tile in gene["tiles"]), 7)
        with self.assertRaisesRegex(ValueError, "outside"):
            workspace_view(self.run, WorkspaceRequest(sample="b", cell_id="001"))

    def test_boundaries_and_geometry_validation(self) -> None:
        """Include polygon edges and reject nonfinite or malformed input geometry."""
        np.testing.assert_array_equal(polygon_mask(np.array([0., 1., 2., 3.]), np.array([1., 1., 1., 1.]), [(0., 0.), (2., 0.), (2., 2.), (0., 2.)]), [True, True, True, False])
        for arguments in ({"polygon": [(0., 0.)]}, {"viewport": (0., 0., 1., 2.)}, {"polygon": [(0., 0.), (1., float("nan")), (2., 0.)]}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                WorkspaceRequest(**arguments)

    def test_endpoint_is_read_only_and_checks_checkpoint_availability(self) -> None:
        """Keep draft exploration isolated from run creation and worker control."""
        manager = Mock()
        manager.get.return_value = {"completed": ["metrics"]}
        manager.path.return_value = self.run
        with patch("sc_analyst.api.jobs", return_value=manager):
            self.assertEqual(qc_workspace("run", self.selection)["summary"]["selected_cells"], 2)
            manager.create.assert_not_called()
            manager.control.assert_not_called()
            manager.get.return_value = {"completed": []}
            with self.assertRaisesRegex(ValueError, "metrics"):
                qc_workspace("run", self.selection)
