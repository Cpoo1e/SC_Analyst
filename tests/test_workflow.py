"""End-to-end artifact checks for manual QC without a local model."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import DoubletSettings, QC_ENGINE_VERSION, RunRequest, Thresholds
from sc_analyst.storage import STAGES, read_json, verify_checkpoint, write_json
from sc_analyst.worker import run_stage


class WorkflowTests(unittest.TestCase):
    """Verify the saved QC contract across scientific stage boundaries."""

    def test_doublet_removal_is_reported_and_exported_with_raw_counts(self) -> None:
        """Carry aligned scores through filtering, gene prevalence, reports and export."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,A,B\n001,3,0\n002,0,5\n003,2,0\n", encoding="utf-8")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.csv", thresholds=Thresholds(min_cells_per_gene=1), doublets=DoubletSettings(mode="remove", threshold=0.5))
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION})
            scores = pd.DataFrame({"doublet_group": ["sample_1"] * 3, "doublet_score": [0.1, 0.8, 0.2]}, index=pd.Index(["001", "002", "003"], name="cell_id"))
            summary = {"method": "Scanpy Scrublet", "batch_key": "sample", "expected_rate": 0.05,
                       "groups": {"sample_1": {"input_cells": 3, "scored_cells": 3, "auto_threshold": 0.5, "warnings": []}}}
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}), patch("sc_analyst.worker.score_doublets", return_value=(scores, summary)):
                for stage in STAGES:
                    run_stage(run, stage)
            output = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            self.assertEqual(list(output.obs_names), ["001", "003"])
            self.assertEqual(list(output.var_names), ["A"])
            np.testing.assert_array_equal(output.X.toarray(), [[3], [2]])
            np.testing.assert_allclose(output.obs["qc_doublet_score"], [0.1, 0.2])
            report = read_json(run / "preview" / "report.json")
            self.assertEqual(report["doublets"]["groups"]["sample_1"]["predicted_doublets"], 1)
            doublet_rule = next(row for row in report["thresholds"] if row["parameter"] == "doublet")
            self.assertEqual(doublet_rule["failed_cells"], 1)
            self.assertEqual(report["thresholds"][-1]["parameter"], "min_cells_per_gene")
            self.assertEqual(report["thresholds"][-1]["failed_genes"], 1)

    def test_export_preserves_existing_qc_annotations(self) -> None:
        """Keep previous annotations aligned and identify the new columns in both provenance records."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            obs = pd.DataFrame({"qc_total_counts": [31, 41], "qc_final_pct_mt": [25, 50],
                                "sc_analyst_qc_n_genes": [11, 12]}, index=["A", "B"])
            ad.AnnData(np.array([[0], [7]]), obs=obs).write_h5ad(root / "counts.h5ad")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.h5ad", thresholds=Thresholds(min_counts=1))
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}):
                for stage in STAGES:
                    if stage != "doublets":
                        run_stage(run, stage)
            result = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            self.assertEqual(list(result.obs_names), ["B"])
            for key in obs:
                self.assertEqual(result.obs.at["B", key], obs.at["B", key])
            columns = json.loads(result.uns["sc_analyst"])["qc_columns"]
            self.assertEqual(columns, read_json(run / "export" / "provenance.json")["qc_columns"])
            self.assertEqual(result.obs.at["B", columns["total_counts"]], 7)
            self.assertEqual(result.obs.at["B", columns["final_pct_mt"]], 0)
            self.assertEqual(result.obs.at["B", columns["n_genes"]], 1)

    def test_manual_workflow_preserves_retained_raw_counts(self) -> None:
        """Run manual stages and check identifiers, counts, reasons and provenance."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,MT-A,B,C\n001,2,8,0\n002,0,5,5\n003,0,0,0\n", encoding="utf-8")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.csv", thresholds=Thresholds(min_genes=1, max_pct_mt=10, min_cells_per_gene=1), disabled=["max_genes", "min_counts", "max_counts"])
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}):
                for stage in STAGES:
                    if stage == "doublets":
                        continue
                    run_stage(run, stage)
                    verify_checkpoint(run / stage)
            output = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            self.assertEqual(list(output.obs_names), ["002"])
            self.assertEqual(list(output.var_names), ["B", "C"])
            np.testing.assert_array_equal(output.X.toarray(), [[5, 5]])
            cells = pd.read_csv(run / "preview" / "cells.tsv", sep="\t", dtype={"cell_id": str}, keep_default_na=False).set_index("cell_id")
            self.assertIn("max_pct_mt", cells.loc["001", "exclusion_reason"])
            self.assertEqual(read_json(run / "preview" / "summary.json")["cells_retained"], 1)
            self.assertIsNone(read_json(run / "plan" / "decision.json")["model"])
            provenance = read_json(run / "export" / "provenance.json")
            for stage in ("import", "metrics", "plan", "preview"):
                checkpoint = provenance["checkpoints"][stage]
                self.assertEqual(checkpoint, read_json(run / stage / "checkpoint.json"))
                self.assertEqual(len(checkpoint["source_sha256"]["science"]), 64)
            self.assertNotIn("doublets", provenance["checkpoints"])
            report = read_json(run / "preview" / "report.json")
            self.assertEqual(report["totals"]["final_counts"], 10)
            self.assertEqual(report["samples"]["sample_1"]["metrics"]["n_genes"]["after"]["quantiles"]["median"], 2)
            self.assertTrue((run / "preview" / "report.html").exists())

    def test_metrics_only_workflow_exports_unchanged_counts_without_a_model(self) -> None:
        """Keep zero-count cells and unexpressed genes unless an explicit rule removes them."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,MT-A,B,C\n001,1,0,0\n002,0,0,0\n", encoding="utf-8")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.csv")
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}), patch("sc_analyst.llm.ollama", side_effect=AssertionError("QC must not use Ollama")):
                for stage in STAGES:
                    if stage == "doublets":
                        continue
                    run_stage(run, stage)
            output = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            np.testing.assert_array_equal(output.X.toarray(), [[1, 0, 0], [0, 0, 0]])
            self.assertEqual(list(output.obs_names), ["001", "002"])
            self.assertTrue(read_json(run / "plan" / "decision.json")["no_filters_selected"])
            self.assertFalse((run / "plan" / "attempts.json").exists())

    def test_adaptive_workflow_filters_known_control_without_inference(self) -> None:
        """Apply the selected mitochondrial MAD rule and preserve the five valid count rows."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,MT-A,B,C\n001,1,49,50\n002,2,48,50\n003,1,59,40\n004,2,58,40\n005,1,39,60\n006,40,0,0\n", encoding="utf-8")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.csv", adaptive=["max_pct_mt"], thresholds=Thresholds(min_cells_per_gene=1))
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}), patch("sc_analyst.llm.ollama", side_effect=AssertionError("QC must not use Ollama")):
                for stage in STAGES:
                    if stage == "doublets":
                        continue
                    run_stage(run, stage)
            output = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            self.assertEqual(list(output.obs_names), ["001", "002", "003", "004", "005"])
            report = read_json(run / "preview" / "report.json")
            rule = next(row for row in report["thresholds"] if row["parameter"] == "max_pct_mt")
            self.assertEqual(rule["value"], 4.0)
            self.assertEqual(rule["failed_cells"], 1)
            self.assertEqual(rule["source"], "Adaptive MAD")
