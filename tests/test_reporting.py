"""Numerical and interpretation checks for the detailed QC report."""

import unittest

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.contracts import RunRequest, Thresholds, validate_code
from sc_analyst.reporting import build_report, gene_groups, html_report, threshold_rows
from sc_analyst.science import calculate_metrics, execute_filters


class ReportTests(unittest.TestCase):
    """Check exclusion accounting, symbol groups, and honest legacy behaviour."""

    def setUp(self) -> None:
        """Construct cells with one overlapping failure and known gene categories."""
        self.data = ad.AnnData(sparse.csr_matrix([[2., 0., 0., 0.], [0., 5., 5., 0.], [0., 0., 0., 0.]]), obs=pd.DataFrame({"sample": ["a", "a", "a"], "cell_type": ["T", "B", None]}, index=["001", "002", "003"]), var=pd.DataFrame(index=["MT-A", "RPL3", "HBB", "OTHER"]))
        self.request = RunRequest(input_path="counts.csv", thresholds=Thresholds(min_genes=2, max_pct_mt=50, min_cells_per_gene=1), disabled=["max_genes", "min_counts", "max_counts"])
        self.code = "qc.apply_sample('a', min_genes=2, max_genes=None, min_counts=None, max_counts=None, max_pct_mt=50)\nqc.filter_genes(min_cells=1)\n"

    def test_overlaps_categories_and_annotations(self) -> None:
        """Count removed cells once while preserving every failed criterion."""
        cells, genes, _ = calculate_metrics(self.data, "MT-")
        plan = validate_code(self.code, ["a"], self.request.thresholds, True, self.request.disabled)
        context = execute_filters(self.code, self.data, cells)
        context.cells["retained"] = context.cell_mask
        genes["retained"] = context.gene_mask
        genes["n_cells_after_cell_filter"] = context.gene_prevalence
        genes["total_counts_after_cell_filter"] = np.asarray(self.data.X[context.cell_mask].sum(axis=0)).ravel()
        report = build_report(context.cells, genes, True)
        rows = threshold_rows(plan, self.request.model_dump(), {"rationales": []}, context.cells)
        low = next(row for row in rows if row["parameter"] == "min_genes")
        high_mt = next(row for row in rows if row["parameter"] == "max_pct_mt")
        self.assertEqual((low["failed_cells"], low["unique_failures"]), (2, 1))
        self.assertEqual((high_mt["failed_cells"], high_mt["unique_failures"]), (1, 0))
        self.assertEqual(sum(item["cells"] for item in report["reason_combinations"]), 2)
        self.assertEqual(report["totals"]["final_counts"], 10)
        self.assertEqual(report["totals"]["counts_removed_with_cells"], 2)
        mt = next(item for item in report["gene_categories"] if item["group"] == "mitochondrial")
        self.assertEqual((mt["before"], mt["removed"], mt["final_counts"]), (1, 1, 0))
        b_cells = next(item for item in report["annotations"] if item["label"] == "B")
        self.assertEqual(b_cells["retained"], 1)
        self.assertEqual(int(np.asarray(report["complexity_density"]["counts"]).sum()), 3)

    def test_symbol_matching_excludes_ribosomal_kinases(self) -> None:
        """Avoid assigning non-ribosomal kinases through a loose RPS prefix."""
        symbols = pd.Series(["RPS6", "RPLP0", "RPSA", "RPS6KA1", "Hba-a1", "ENSG00001"])
        self.assertEqual(gene_groups(symbols, np.zeros(6, dtype=bool)).tolist(), ["ribosomal", "ribosomal", "ribosomal", "other", "haemoglobin", "other"])

    def test_optional_doublet_report_renders_coverage_and_escapes_labels(self) -> None:
        """Render doublet counts, unresolved thresholds and warnings as escaped HTML."""
        cells, genes, _ = calculate_metrics(self.data, "MT-")
        report = build_report(cells, genes, True)
        report["doublets"] = {
            "mode": "score", "basis": "Original <counts>",
            "groups": {"<capture>": {"input_cells": 3, "scored_cells": 2, "threshold": None,
                                     "predicted_doublets": 0, "unassessed_cells": 3}},
            "warnings": ["Inspect <threshold>"],
        }
        document = html_report("run", report, [], "QC rules", self.code)
        self.assertIn("Optional doublet analysis", document)
        self.assertIn("<td>&lt;capture&gt;</td><td>3</td><td>2</td><td>—</td><td>0</td><td>3</td>", document)
        self.assertIn("Original &lt;counts&gt;", document)
        self.assertIn("Inspect &lt;threshold&gt;", document)
        self.assertNotIn("<capture>", document)
        report["doublets"]["mode"] = "off"
        self.assertNotIn("Optional doublet analysis", html_report("run", report, [], "QC rules", self.code))

    def test_shared_bins_include_lower_final_counts(self) -> None:
        """Retain every after-filter observation even below the input minimum."""
        cells, genes, _ = calculate_metrics(self.data[:2], "MT-")
        cells["retained"] = [True, True]
        cells["exclusion_reason"] = ""
        cells["final_total_counts"] = [0., 0.]
        genes["retained"] = False
        genes["n_cells_after_cell_filter"] = genes["n_cells"]
        genes["total_counts_after_cell_filter"] = genes["total_counts"]
        report = build_report(cells, genes, True)
        metric = report["samples"]["a"]["metrics"]["total_counts"]
        self.assertEqual(sum(metric["after"]["histogram"]["counts"]), 2)
        self.assertEqual(metric["before"]["histogram"]["edges"], metric["after"]["histogram"]["edges"])
        self.assertEqual(report["totals"]["final_counts"], 0)

    def test_legacy_does_not_invent_final_counts(self) -> None:
        """Show missing final-matrix statistics as unavailable in older checkpoints."""
        cells, genes, _ = calculate_metrics(self.data, "MT-")
        cells["retained"] = [False, True, False]
        cells["exclusion_reason"] = ["min_genes;", "", "min_genes;"]
        genes["retained"] = [False, True, True, False]
        genes["n_cells_after_cell_filter"] = [0, 1, 1, 0]
        report = build_report(cells, genes, True)
        self.assertIsNone(report["totals"]["final_counts"])
        self.assertIn("legacy", report["after_basis"])
        document = html_report("<script>bad</script>", report, [], "<script>model</script>", self.code)
        self.assertNotIn("<script>", document)
        self.assertIn("&lt;script&gt;", document)


    def test_missing_mt_is_not_attributed_to_the_model(self) -> None:
        """Keep unavailable mitochondrial evidence distinct from an automatic decision."""
        request = self.request.model_copy(update={"thresholds": Thresholds(min_genes=2, min_cells_per_gene=1)})
        plan = {"samples": {"a": {"min_genes": 2, "max_genes": None, "min_counts": None, "max_counts": None, "max_pct_mt": None}}, "min_cells": 1}
        rows = threshold_rows(plan, request.model_dump(), {"model": {"name": "local"}}, mt_available=False)
        mitochondrial = next(row for row in rows if row["parameter"] == "max_pct_mt")
        self.assertEqual(mitochondrial["source"], "Unavailable / disabled")
