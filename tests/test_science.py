"""Numerical checks against a hand-calculated count matrix."""

import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.contracts import Thresholds, validate_code
from sc_analyst.science import FilterContext, calculate_metrics, prepare_counts
from sc_analyst.storage import environment, read_cells, seal_checkpoint, verify_checkpoint


def dataset() -> ad.AnnData:
    """Return three cells with known gene counts and mitochondrial fractions."""
    return ad.AnnData(sparse.csr_matrix([[2., 8., 0.], [0., 5., 5.], [0., 0., 0.]]), obs=pd.DataFrame({"sample": ["a", "a", "b"]}, index=["001", "002", "003"]), var=pd.DataFrame(index=["MT-A", "B", "C"]))


class ScienceTests(unittest.TestCase):
    """Check raw-count preservation and exclusion semantics."""

    def test_invalid_duplicate_entries_cannot_cancel_into_valid_counts(self) -> None:
        """Validate stored entries before sparse canonicalisation combines them."""
        for constructor in (sparse.csr_matrix, sparse.csc_matrix):
            for values in ([-1.0, 2.0], [0.5, 0.5]):
                with self.subTest(format=constructor.__name__, values=values):
                    matrix = constructor((values, [0, 0], [0, 2]), shape=(1, 1))
                    data = ad.AnnData(matrix, obs=pd.DataFrame(index=["001"]), var=pd.DataFrame(index=["A"]))
                    with patch("sc_analyst.science.read_counts", return_value=data), self.assertRaisesRegex(ValueError, "integer raw counts"):
                        prepare_counts(Path("input.h5ad"), None, None)

    def test_integer_precision_is_checked_before_float_conversion_and_after_sum(self) -> None:
        """Reject oversized stored integers and oversized sums of duplicate entries."""
        for values in (np.array([2**53 + 1], dtype=np.uint64), np.array([2**52, 2**52], dtype=np.uint64)):
            data = ad.AnnData(sparse.csr_matrix((values, np.zeros(len(values), dtype=int), [0, len(values)]), shape=(1, 1)), obs=pd.DataFrame(index=["001"]), var=pd.DataFrame(index=["A"]))
            with self.subTest(values=values), patch("sc_analyst.science.read_counts", return_value=data), self.assertRaisesRegex(ValueError, "exact integer"):
                prepare_counts(Path("input.h5ad"), None, None)

    def test_valid_duplicate_counts_are_summed_without_mutating_source(self) -> None:
        """Keep legitimate sparse duplicate entries while preserving original input."""
        data = ad.AnnData(sparse.csr_matrix(([2.0, 3.0], [0, 0], [0, 2]), shape=(1, 1)), obs=pd.DataFrame(index=["001"]), var=pd.DataFrame(index=["A"]))
        with patch("sc_analyst.science.read_counts", return_value=data):
            result = prepare_counts(Path("input.h5ad"), None, None)
        self.assertEqual(result.X[0, 0], 5)
        np.testing.assert_array_equal(data.X.data, [2, 3])

    def test_mtx_entries_are_validated_before_reader_combines_duplicates(self) -> None:
        """Exercise real 10x files rather than only preconstructed AnnData matrices."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "features.tsv").write_text("g1\tA\tGene Expression\n", encoding="utf-8")
            (root / "barcodes.tsv").write_text("001\n", encoding="utf-8")
            for first, second in ((-1, 2), (0.5, 0.5)):
                (root / "matrix.mtx").write_text(f"%%MatrixMarket matrix coordinate real general\n1 1 2\n1 1 {first}\n1 1 {second}\n", encoding="utf-8")
                with self.subTest(first=first), self.assertRaisesRegex(ValueError, "integer raw counts"):
                    prepare_counts(root, None, None)

    def test_h5ad_reads_only_selected_layer_and_axes(self) -> None:
        """Skip unused X, raw, other layers and embeddings while preserving both axes."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            path = Path(directory) / "data.h5ad"
            data = dataset()
            data.layers["counts"] = data.X.tocsc()
            data.X = data.X * 0.25
            data.raw = data
            data.obs["donor"] = ["001", "1", "NA"]
            data.var["gene_symbols"] = ["mt-a", "B", "C"]
            data.obsm["unused"] = np.ones((3, 2))
            data.write_h5ad(path)
            with patch("sc_analyst.science.ad.read_h5ad", side_effect=AssertionError("read entire file")):
                counts = prepare_counts(path, None, "counts")
                with self.assertRaisesRegex(ValueError, "does not exist"):
                    prepare_counts(path, None, "missing")
                with self.assertRaisesRegex(ValueError, "integer raw counts"):
                    prepare_counts(path, None, None)
            self.assertTrue(sparse.isspmatrix_csr(counts.X))
            np.testing.assert_array_equal(counts.X.toarray(), dataset().X.toarray())
            self.assertTrue(counts.var_names.equals(data.var_names))
            self.assertEqual(list(counts.var["gene_symbols"]), ["mt-a", "B", "C"])
            self.assertFalse(counts.layers or counts.obsm or counts.raw)
            cells, _, _ = calculate_metrics(counts, "MT-")
            path = path.with_suffix(".tsv")
            cells.to_csv(path, sep="\t")
            self.assertEqual(list(read_cells(path)["metadata__donor"]), ["001", "1", "NA"])

    def test_canonical_detections_and_retained_blocks_match_dense_reference(self) -> None:
        """Exercise explicit zeros, duplicates, empty blocks and a partial last block."""
        data = dataset()
        data.X = sparse.csr_matrix(([0., 1., 1., 8., 5., 5.], [2, 0, 0, 1, 1, 2], [0, 4, 6, 6]), shape=(3, 3))
        cells, genes, _ = calculate_metrics(data, "MT-")
        np.testing.assert_array_equal(cells["n_genes"], [2, 2, 0])
        np.testing.assert_array_equal(genes["n_cells"], [1, 2, 1])
        self.assertEqual(data.X.nnz, 6)
        dense = np.zeros((4100, 3))
        dense[[0, 2047, 4096, 4099]] = [[1, 0, 3], [0, 4, 5], [2, 0, 1], [0, 1, 0]]
        data = ad.AnnData(sparse.csr_matrix(dense))
        data.obs["sample"] = "A"
        cells, _, _ = calculate_metrics(data, "MT-")
        plan = {"samples": {"A": Thresholds(min_counts=2).model_dump()}, "min_cells": 2}
        result = FilterContext(plan, data, cells)
        retained = dense[dense.sum(axis=1) >= 2]
        np.testing.assert_array_equal(result.gene_counts, retained.sum(axis=0))
        np.testing.assert_array_equal(result.gene_prevalence, (retained > 0).sum(axis=0))
        np.testing.assert_array_equal(result.gene_mask, [True, False, True])
        with self.assertRaisesRegex(ValueError, "cell IDs"):
            FilterContext(plan, data, cells.iloc[::-1])

    def test_table_import_preserves_quoted_ids_and_rejects_ragged_rows(self) -> None:
        """Never truncate an extra count or rename a gene matching the ID header."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            path = Path(directory) / "counts.csv"
            path.write_text('ID,ID,B\n"cell,1",0,1\n', encoding="utf-8")
            data = prepare_counts(path, None, None)
            self.assertEqual(list(data.obs_names), ["cell,1"])
            self.assertEqual(list(data.var_names), ["ID", "B"])
            for row in ("001,1", "001,1,2,3"):
                path.write_text("cell,A,B\n" + row + "\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "number of columns"):
                    prepare_counts(path, None, None)

    def test_metrics_match_manual_calculation(self) -> None:
        """Confirm totals, detections and zero-count mitochondrial handling."""
        data = dataset()
        before = data.X.copy()
        cells, genes, summary = calculate_metrics(data, "mt-")
        np.testing.assert_array_equal(cells["total_counts"], [10, 10, 0])
        np.testing.assert_array_equal(cells["n_genes"], [2, 2, 0])
        np.testing.assert_array_equal(cells["pct_mt"], [20, 0, 0])
        np.testing.assert_array_equal(genes["n_cells"], [1, 2, 1])
        self.assertEqual(summary["mt_genes"], 1)
        self.assertEqual((before != data.X).nnz, 0)

    def test_gene_filter_uses_retained_cells(self) -> None:
        """Check inclusive cell thresholds and post-cell-filter gene prevalence."""
        data = dataset()
        cells, _, _ = calculate_metrics(data, "MT-")
        code = "qc.apply_sample('a', min_genes=1, max_genes=None, min_counts=None, max_counts=None, max_pct_mt=10)\nqc.apply_sample('b', min_genes=1, max_genes=None, min_counts=None, max_counts=None, max_pct_mt=10)\nqc.filter_genes(min_cells=1)\n"
        plan = validate_code(code, ["a", "b"], Thresholds(), True)
        context = FilterContext(plan, data, cells)
        np.testing.assert_array_equal(context.cell_mask, [False, True, False])
        np.testing.assert_array_equal(context.gene_mask, [False, True, True])
        self.assertIn("max_pct_mt", context.cells.loc["001", "exclusion_reason"])
        self.assertIn("min_genes", context.cells.loc["003", "exclusion_reason"])

    def test_csv_identifiers_and_invalid_inputs(self) -> None:
        """Preserve zero-prefixed identifiers and reject duplicate or normalised data."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            path = Path(directory) / "counts.csv"
            path.write_text("cell_id,G1,G2\n001,1,2\n002,3,0\n", encoding="utf-8")
            data = prepare_counts(path, None, None)
            self.assertEqual(list(data.obs_names), ["001", "002"])
            path.write_text(",G1,G2\n001,1,2\n002,3,0\n", encoding="utf-8")
            unnamed = prepare_counts(path, None, None)
            self.assertEqual(list(unnamed.obs_names), ["001", "002"])
            self.assertEqual(list(unnamed.var_names), ["G1", "G2"])
            np.testing.assert_array_equal(unnamed.X.toarray(), [[1, 2], [3, 0]])
            tsv = Path(directory) / "counts.tsv"
            tsv.write_text("\tG1\tG2\n001\t1\t2\n002\t3\t0\n", encoding="utf-8")
            self.assertEqual(list(prepare_counts(tsv, None, None).obs_names), ["001", "002"])
            path.write_text("cell_id,G1,G1\n001,1,2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare_counts(path, None, None)
            path.write_text("cell_id,G1\n001,0.5\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                prepare_counts(path, None, None)

    def test_checkpoint_detects_corruption(self) -> None:
        """Refuse reuse after saved artifact contents change."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            artifact = root / "result.txt"
            artifact.write_text("original", encoding="utf-8")
            seal_checkpoint(root, "metrics", environment())
            verify_checkpoint(root)
            artifact.write_text("changed", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_checkpoint(root)
