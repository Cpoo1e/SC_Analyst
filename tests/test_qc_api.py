"""Boundary checks for paginated QC record inspection."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sc_analyst.api import qc_table


class QCTableTests(unittest.TestCase):
    """Preserve exact identifiers and literal searches without unbounded responses."""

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
