"""Persistence, branching, safe deletion and compact export regression tests."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst import api
from sc_analyst.contracts import ProjectRemoval, RunRequest, Thresholds
from sc_analyst.runs import RunManager
from sc_analyst.snapshots import selection, table_chunks
from sc_analyst.storage import read_json, write_json
from sc_analyst.worker import reconstruct, run_stage


class ProjectTests(TestCase):
    """Exercise the saved project lifecycle on a small raw matrix."""

    def setUp(self) -> None:
        """Keep the test source separate from managed checkpoints."""
        self.root = Path(self.enterContext(TemporaryDirectory(dir=Path(__file__).parent)))
        self.enterContext(patch.dict(os.environ, SC_DATA_ROOT=str(self.root)))
        self.source = self.root / "counts.csv"
        self.source.write_text("cell_id,A,B,MT-C\n001,2,0,0\n002,3,4,0\n003,4,0,1\n", encoding="utf-8")
        self.jobs = RunManager(self.root / "projects")
        self.enterContext(patch.object(api, "manager", self.jobs))
        self.enterContext(patch.object(self.jobs, "start"))

    def version(self, minimum: int, parent: str | None = None, prevalence: int = 1) -> Path:
        """Apply an explicit configuration through the normal worker stages."""
        request = RunRequest(input_path=self.source.name, thresholds=Thresholds(min_counts=minimum, min_cells_per_gene=prevalence))
        run = api.revise_run(parent, request) if parent else api.create_run(request)
        path = self.jobs.path(run["id"])
        for stage in ("import", "metrics", "plan", "preview", "export"):
            if stage not in run["completed"]:
                run_stage(path, stage)
                self.jobs._finish_stage(path, stage, recovered=False)
        return path

    def test_branches_share_counts_and_reconstruct_after_restart(self) -> None:
        """Retain exact cell IDs, raw values and gene selections across sibling branches."""
        first = self.version(1)
        self.source.rename(self.root / "moved.csv")
        child = self.version(3, first.name, 2)
        sibling = self.version(6, first.name)
        self.jobs.rename(first.name, "Initial rules")
        self.assertEqual(api.list_projects()[0]["name"], "counts.csv")
        self.jobs.rename_project(first.name, "PBMC")
        self.jobs.rename(child.name, "With gene filtering")
        restarted = RunManager(self.jobs.root)
        projects = restarted.projects()
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[first.name].summary()["name"], "PBMC")
        history = restarted.project_history(child.name)
        self.assertEqual([row["parent_id"] for row in history], [first.name, first.name, None])
        self.assertEqual([row["cells_retained"] for row in history], [1, 2, 3])
        self.assertEqual(history[1]["name"], "With gene filtering")
        for path in (child, sibling):
            for shared in ("import/counts.h5ad", "metrics/cells.tsv", "metrics/genes.tsv"):
                self.assertTrue((path / shared).samefile(first / shared))
            self.assertFalse((path / "preview/cells.tsv").exists())
            self.assertFalse((path / "preview/genes.tsv").exists())
            self.assertFalse((path / "export/filtered_counts.h5ad").exists())
        self.assertEqual(len(list(self.jobs.root.rglob("*.h5ad"))), 3)
        for path in (first, child, sibling):
            for kind in ("cells", "genes"):
                table = pd.concat(table_chunks(path / "preview" / (kind + ".tsv")))
                np.testing.assert_array_equal(table["retained"] == "True", selection(path, kind))
        with restarted.prepare_matrix(child.name) as destination:
            data = ad.read_h5ad(Path(destination) / "filtered_counts.h5ad")
            self.assertEqual(list(data.obs_names), ["002", "003"])
            self.assertEqual(list(data.var_names), ["A"])
            np.testing.assert_array_equal(data.X.toarray(), [[3], [4]])
            np.testing.assert_array_equal(data.obs["qc_final_total_counts"], [3, 4])
        self.assertFalse(Path(destination).exists())
        self.assertEqual(ad.read_h5ad(first / "import/counts.h5ad").shape, (3, 3))
        self.jobs.remove(sibling.name)
        next_child = self.version(4, child.name)
        self.assertEqual(self.jobs.get(next_child.name)["version"], 4)

    def test_corruption_and_unavailable_links_stop_safely(self) -> None:
        """Reject damaged masks and never fall back to copying the matrix."""
        first = self.version(1)
        with patch("sc_analyst.runs.os.link", side_effect=OSError), self.assertRaisesRegex(ValueError, "hard-link"):
            self.version(4, first.name)
        self.assertEqual(len(self.jobs.list_runs()), 1)
        (first / "preview/selection.npz").write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "integrity"):
            selection(first, "cells")
        with self.assertRaisesRegex(ValueError, "verification"):
            reconstruct(first, self.root)
        self.assertFalse((self.root / "filtered_counts.h5ad").exists())

    def test_preview_tables_match_legacy_results_and_reject_missing_columns(self) -> None:
        """Compare saved and reconstructed measurements under cell and gene filtering."""
        for minimum, prevalence in [(1, 1), (2, 2), (3, 1), (3, 2)]:
            with self.subTest(minimum=minimum, prevalence=prevalence):
                compact = self.version(minimum, prevalence=prevalence)
                request = RunRequest.model_validate(self.jobs.get(compact.name)["request"])
                legacy = self.jobs.create(request, compact.name)
                path = self.jobs.path(legacy["id"])
                del legacy["snapshot_format"]
                write_json(path / "run.json", legacy)
                run_stage(path, "plan")
                run_stage(path, "preview")
                for kind in ("cells", "genes"):
                    table = "preview/" + kind + ".tsv"
                    actual = pd.concat(table_chunks(compact / table))
                    expected = pd.concat(table_chunks(path / table))
                    self.assertEqual(set(actual), set(expected))
                    for column in expected:
                        if column.startswith("final_"):
                            np.testing.assert_allclose(pd.to_numeric(actual[column]), pd.to_numeric(expected[column]), equal_nan=True)
                        else:
                            self.assertEqual(actual[column].tolist(), expected[column].tolist())
                (compact / "preview/cells.delta.tsv.gz").unlink()
                with self.assertRaisesRegex(ValueError, "integrity"):
                    api.qc_table(compact.name, offset=0, limit=20)

    def test_confirmation_is_scoped_and_deletion_is_recoverable_until_commit(self) -> None:
        """Protect active and changed histories and restore interrupted detachments."""
        first = self.version(1)
        other = self.version(1)
        body = ProjectRemoval(project_id=first.name, latest_id=first.name, version_count=1, confirmed=False)
        with self.assertRaisesRegex(ValueError, "Confirm"):
            api.remove_project(first.name, body)
        body.confirmed = True
        with self.assertRaisesRegex(ValueError, "Confirm"):
            api.remove_project(other.name, body)
        child = self.version(4, first.name)
        with self.assertRaisesRegex(ValueError, "changed"):
            api.remove_project(first.name, body)
        body.latest_id, body.version_count = child.name, 2
        self.jobs.active = first.name
        with self.assertRaisesRegex(ValueError, "Pause"):
            api.remove_project(first.name, body)
        self.jobs.active = None
        pending = self.jobs.root / (".detaching-" + first.name)
        pending.mkdir()
        child.rename(pending / child.name)
        self.assertEqual(len(RunManager(self.jobs.root).project_history(first.name)), 2)
        self.jobs.rename_project(first.name, "Delete me")
        self.assertTrue(api.remove_project(first.name, body)["removed"])
        self.assertEqual(list(self.jobs.root.iterdir()), [other])
        self.assertTrue(self.source.is_file())

    def test_legacy_numbers_survive_removal(self) -> None:
        """Assign older records stable numbers before a middle version disappears."""
        first = self.version(1)
        middle = self.version(3, first.name)
        last = self.version(6, middle.name)
        for path in (first, middle, last):
            manifest = read_json(path / "run.json")
            for key in ("project_id", "version", "retention"):
                del manifest[key]
            write_json(path / "run.json", manifest)
        self.jobs.remove(middle.name)
        self.assertEqual([row["version"] for row in self.jobs.project_history(last.name)], [3, 1])
