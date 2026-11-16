"""End-to-end artifact checks for manual QC without a local model."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import RunRequest, Thresholds
from sc_analyst.storage import STAGES, read_json, verify_checkpoint, write_json
from sc_analyst.worker import run_stage


class WorkflowTests(unittest.TestCase):
    """Verify the saved QC contract across scientific stage boundaries."""

    def test_manual_workflow_preserves_retained_raw_counts(self) -> None:
        """Run manual stages and check identifiers, counts, reasons and provenance."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,MT-A,B,C\n001,2,8,0\n002,0,5,5\n003,0,0,0\n", encoding="utf-8")
            run = root / "run"
            run.mkdir()
            request = RunRequest(input_path="counts.csv", thresholds=Thresholds(min_genes=1, max_pct_mt=10, min_cells_per_gene=1), disabled=["max_genes", "min_counts", "max_counts"])
            write_json(run / "run.json", {"request": request.model_dump()})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}):
                for stage in STAGES:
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
            self.assertTrue((run / "export" / "provenance.json").exists())
            report = read_json(run / "preview" / "report.json")
            self.assertEqual(report["totals"]["final_counts"], 10)
            self.assertEqual(report["samples"]["sample_1"]["metrics"]["n_genes"]["after"]["quantiles"]["median"], 2)
            self.assertTrue((run / "preview" / "report.html").exists())
