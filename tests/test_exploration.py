"""Checks for read-only gene exploration from saved count-matrix checkpoints."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.api import qc_gene, qc_genes
from sc_analyst.exploration import find_genes, gene_profile, read_gene_values
from sc_analyst.science import calculate_metrics


class GeneExplorationTests(unittest.TestCase):
    """Preserve exact feature identity, expression values and cell alignment."""

    def setUp(self) -> None:
        """Write small immutable input and reordered preview fixtures inside the repository."""
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name)
        for stage in ("import", "metrics", "preview"):
            (self.run / stage).mkdir()
        data = ad.AnnData(sparse.csr_matrix([[1., 2., 0., 0.], [0., 4., 2., 0.], [5., 0., 1., 0.], [0., 1., 0., 0.]]), obs=pd.DataFrame({"sample": ["a", "a", "b", "b"]}, index=["001", "002", "003", "004"]), var=pd.DataFrame({"gene_symbols": ["DUP", "DUP", "MARK", "ZERO"]}, index=["g001", "g002", "g003", "g004"]))
        data.obs_names.name = "cell_id"
        data.var_names.name = "gene_id"
        data.write_h5ad(self.run / "import" / "counts.h5ad")
        cells, genes, _ = calculate_metrics(data, "MT-")
        cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        cells["retained"] = [True, False, True, False]
        cells.iloc[::-1].to_csv(self.run / "preview" / "cells.tsv", sep="\t")
        genes["retained"] = [True, False, False, False]
        genes.to_csv(self.run / "preview" / "genes.tsv", sep="\t")

    def test_search_is_literal_and_keeps_duplicate_symbols_separate(self) -> None:
        """Return exact IDs rather than merging two genes with the same symbol."""
        found = find_genes(self.run, "dup", 12)
        self.assertEqual([gene["id"] for gene in found], ["g002", "g001"])
        self.assertEqual([gene["input_counts"] for gene in found], [7.0, 6.0])
        self.assertEqual(find_genes(self.run, ".*", 12), [])
        self.assertEqual(find_genes(self.run, "g003", 1)[0]["symbol"], "MARK")
        self.assertEqual(len(find_genes(self.run, "", 2)), 2)

    def test_profile_uses_cell_ids_and_all_selected_cells(self) -> None:
        """Recover raw expression and exact totals despite reordered preview rows."""
        source = self.run / "import" / "counts.h5ad"
        original = hashlib.sha256(source.read_bytes()).hexdigest()
        profile = gene_profile(self.run, "a", "g002", "preview", "all")
        self.assertEqual(profile["summary"]["sample_input_cells"], 2)
        self.assertEqual(profile["summary"]["view_cells"], 2)
        self.assertEqual(profile["summary"]["total_raw_counts"], 6.0)
        self.assertEqual(profile["summary"]["mean_raw_counts"], 3.0)
        self.assertEqual(profile["summary"]["detected_cells"], 2)
        counts = np.asarray(profile["density"]["counts"])
        means = np.asarray(profile["density"]["mean_counts"])
        self.assertEqual(int(counts.sum()), 2)
        self.assertAlmostEqual(float((counts * means).sum()), 6.0)
        self.assertFalse(profile["gene"]["retained_in_export"])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original)

    def test_retained_and_removed_views_use_the_correct_population(self) -> None:
        """Keep shared axes and histogram bins while selecting different saved masks."""
        retained = gene_profile(self.run, "a", "g002", "preview", "retained")
        removed = gene_profile(self.run, "a", "g002", "preview", "removed")
        self.assertEqual(retained["summary"]["total_raw_counts"], 2.0)
        self.assertEqual(removed["summary"]["total_raw_counts"], 4.0)
        self.assertEqual(retained["summary"]["view_cells"], 1)
        self.assertEqual(retained["density"]["xedges"], removed["density"]["xedges"])
        self.assertEqual(retained["distribution"]["before"]["histogram"]["edges"], removed["distribution"]["after"]["histogram"]["edges"])
        self.assertEqual(sum(retained["distribution"]["after"]["histogram"]["counts"]), 1)

    def test_gene_reads_include_cells_across_storage_blocks(self) -> None:
        """Read separated sample rows without omitting cells at chunk boundaries."""
        count = 2050
        matrix = sparse.csr_matrix(([1., 7.], ([0, count - 1], [0, 0])), shape=(count, 1))
        samples = ["b"] * count
        samples[0] = samples[-1] = "a"
        data = ad.AnnData(matrix, obs=pd.DataFrame({"sample": samples}, index=[f"{index:05d}" for index in range(count)]), var=pd.DataFrame({"gene_symbols": ["GENE"]}, index=["g001"]))
        data.obs_names.name = "cell_id"
        data.var_names.name = "gene_id"
        data.write_h5ad(self.run / "import" / "counts.h5ad")
        cells, genes, _ = calculate_metrics(data, "MT-")
        cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        profile = gene_profile(self.run, "a", "g001", "metrics", "all")
        self.assertEqual(profile["summary"]["view_cells"], 2)
        self.assertEqual(profile["summary"]["total_raw_counts"], 8.0)
        self.assertEqual(profile["summary"]["detected_cells"], 2)

    def test_zero_expression_remains_zero_and_is_not_a_missing_feature(self) -> None:
        """Include non-expressing cells in means and detection denominators."""
        profile = gene_profile(self.run, "a", "g004", "metrics", "all")
        self.assertEqual(profile["summary"]["view_cells"], 2)
        self.assertEqual(profile["summary"]["detected_cells"], 0)
        self.assertEqual(profile["summary"]["mean_raw_counts"], 0.0)
        self.assertIsNone(profile["gene"]["retained_in_export"])
        self.assertTrue(all(value == 0 for row in profile["density"]["detection_percent"] for value in row))

    def test_shared_reader_aligns_dense_and_sparse_rows_without_changing_counts(self) -> None:
        """Both QC views read identical values even when the saved cell order differs."""
        source = self.run / "import" / "counts.h5ad"
        cells = pd.read_csv(self.run / "preview" / "cells.tsv", sep="\t", index_col="cell_id", dtype={"cell_id": str})
        for dense in (False, True):
            with self.subTest(dense=dense):
                if dense:
                    data = ad.read_h5ad(source)
                    data.X = data.X.toarray()
                    data.write_h5ad(source)
                original = hashlib.sha256(source.read_bytes()).hexdigest()
                values, symbol = read_gene_values(self.run, cells, "g002", cells["sample"].eq("a").to_numpy())
                self.assertEqual(symbol, "DUP")
                np.testing.assert_array_equal(values, [0, 0, 4, 2])
                empty, _ = read_gene_values(self.run, cells, "g002", np.zeros(len(cells), dtype=bool))
                np.testing.assert_array_equal(empty, np.zeros(len(cells)))
                self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), original)

    def test_unknown_ids_samples_and_unavailable_retention_are_rejected(self) -> None:
        """Reject invalid selections without interpreting query values as paths."""
        for sample, gene, stage, state in (("a", "../../outside", "metrics", "all"), ("missing", "g001", "metrics", "all"), ("a", "g001", "metrics", "retained"), ("a", "g001", "preview", "unknown")):
            with self.subTest(sample=sample, gene=gene, state=state), self.assertRaises(ValueError):
                gene_profile(self.run, sample, gene, stage, state)

    def test_api_reads_only_completed_checkpoints_without_run_controls(self) -> None:
        """Expose gene data without starting, revising or changing a scientific run."""
        manager = Mock()
        manager.path.return_value = self.run
        manager.get.return_value = {"completed": ["import", "metrics"]}
        with patch("sc_analyst.api.jobs", return_value=manager):
            self.assertEqual(len(qc_genes("run", query="", limit=2)["genes"]), 2)
            self.assertEqual(qc_gene("run", "g002", "a")["stage"], "metrics")
            manager.get.return_value = {"completed": ["import"]}
            with self.assertRaises(ValueError):
                qc_genes("run", query="", limit=2)
        manager.start.assert_not_called()
        manager.create.assert_not_called()
        manager.control.assert_not_called()
