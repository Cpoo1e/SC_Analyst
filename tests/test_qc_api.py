"""Boundary checks for paginated QC record inspection."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import pandas as pd

from sc_analyst.api import qc_report, qc_table


class QCTableTests(unittest.TestCase):
    """Preserve exact identifiers and literal searches without unbounded responses."""

    def test_shared_capture_coverage_uses_individual_cell_calls(self) -> None:
        """Count missing calls per sample even for reports saved before coverage was added."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "metrics").mkdir()
            (root / "metrics" / "report.json").write_text('{"samples":{"A":{},"B":{}}}', encoding="utf-8")
            (root / "metrics" / "cells.tsv").write_text("cell_id\tsample\n01\tA\n02\tB\n03\tB\n", encoding="utf-8")
            (root / "doublets").mkdir()
            (root / "doublets" / "cells.tsv").write_text(
                "cell_id\tdoublet_group\tdoublet_score\n03\tshared\t\n01\tshared\t0.1\n02\tshared\t0.8\n", encoding="utf-8")
            (root / "doublets" / "summary.json").write_text(
                '{"batch_key":"capture","expected_rate":0.05,"groups":{"shared":{"auto_threshold":0.5,"warnings":[]}}}', encoding="utf-8")
            manager = Mock()
            manager.path.return_value = root
            run = {"completed": ["metrics", "doublets"], "request": {"input_path": "counts.csv",
                   "doublets": {"mode": "score", "batch_key": "capture"}}}
            with patch("sc_analyst.api.jobs", return_value=manager), patch("sc_analyst.api.get_run", return_value=run):
                report = qc_report("run")["report"]
            self.assertEqual(report["samples"]["A"]["unassessed_cells"], 0)
            self.assertEqual(report["samples"]["B"]["unassessed_cells"], 1)
            self.assertEqual(report["doublets"]["groups"]["shared"]["unassessed_cells"], 1)

    def test_pagination_and_literal_filters(self) -> None:
        """Filter removed cells and page through original zero-prefixed IDs."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "preview").mkdir()
            (root / "preview" / "cells.tsv").write_text("cell_id\tsample\tretained\texclusion_reason\n001\ta\tFalse\tmin_genes;max_pct_mt;\n002\ta\tTrue\t\n003\tb\tFalse\tmin_genes;\n", encoding="utf-8")
            manager = Mock()
            manager.get.return_value = {"completed": ["metrics", "preview"]}
            manager.path.return_value = root
            with patch("sc_analyst.api.jobs", return_value=manager):
                first = qc_table("run", kind="cells", state="removed", sample="", reason="min_genes", query="", offset=0, limit=1)
                self.assertEqual(first["rows"][0]["cell_id"], "001")
                self.assertTrue(first["has_more"])
                second = qc_table("run", kind="cells", state="removed", sample="", reason="min_genes", query="", offset=1, limit=1)
                self.assertEqual(second["rows"][0]["cell_id"], "003")
                self.assertFalse(second["has_more"])
                literal = qc_table("run", kind="cells", state="all", sample="", reason="", query=".*", offset=0, limit=50)
                self.assertEqual(literal["rows"], [])

    def test_retention_requires_preview(self) -> None:
        """Do not label input metric rows as retained before filters run."""
        manager = Mock()
        manager.get.return_value = {"completed": ["import", "metrics"]}
        with patch("sc_analyst.api.jobs", return_value=manager), self.assertRaises(ValueError):
            qc_table("run", kind="cells", state="removed", sample="", reason="", query="", offset=0, limit=50)

    def test_early_pagination_closes_the_file_reader(self) -> None:
        """Release the TSV handle even when the requested page stops iteration early."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "metrics").mkdir()
            path = root / "metrics" / "cells.tsv"
            path.write_text("cell_id\tsample\n001\ta\n002\ta\n003\ta\n", encoding="utf-8")
            manager = Mock()
            manager.get.return_value = {"completed": ["metrics"]}
            manager.path.return_value = root
            reader = pd.read_csv(path, sep="\t", dtype=str, keep_default_na=False, chunksize=10000)
            with patch("sc_analyst.api.jobs", return_value=manager), patch("sc_analyst.api.pd.read_csv", return_value=reader):
                result = qc_table("run", kind="cells", state="all", sample="", reason="", query="", offset=0, limit=1)
            self.assertTrue(result["has_more"])
            self.assertTrue(reader.handles.handle.closed)
