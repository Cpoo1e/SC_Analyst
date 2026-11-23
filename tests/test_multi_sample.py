"""Combined imports, explicit MAD populations and sample exception regressions."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import DoubletSettings, QC_ENGINE_VERSION, RunRequest, SampleInput, Thresholds, validate_code
from sc_analyst.qc import build_policy
from sc_analyst.runs import RunManager
from sc_analyst.doublets import score_doublets
from sc_analyst.exploration import gene_profile
from sc_analyst.reporting import build_report
from sc_analyst.science import calculate_metrics, prepare_combined_counts
from sc_analyst.storage import STAGES, environment, read_json, seal_checkpoint, write_json
from sc_analyst.worker import run_stage
from sc_analyst.workspace import WorkspaceRequest, sample_comparison, workspace_population


class CombinedImportTests(unittest.TestCase):
    """Preserve raw matrices and identities when several samples share barcodes."""

    def test_alignment_original_barcodes_and_explicit_metadata(self) -> None:
        """Reorder matching genes while retaining duplicate cross-sample barcodes safely."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "a.csv").write_text("cell_id,MT-A,B\n001,2,8\n002,0,5\n", encoding="utf-8")
            (root / "b.csv").write_text("cell_id,B,MT-A\n001,7,1\n003,3,0\n", encoding="utf-8")
            sources = [SampleInput(sample_id="A", input_path="a.csv", capture_id="capture_a", donor="donor1"), SampleInput(sample_id="B", input_path="b.csv", capture_id="capture_b", condition="treated")]
            data = prepare_combined_counts([(item, root / item.input_path, None) for item in sources])
            self.assertTrue(data.obs_names.is_unique)
            self.assertEqual(list(data.obs["original_cell_id"]), ["001", "002", "001", "003"])
            self.assertEqual(list(data.obs["sample"]), ["A", "A", "B", "B"])
            self.assertEqual(list(data.obs["capture"]), ["capture_a", "capture_a", "capture_b", "capture_b"])
            self.assertEqual(list(data.obs["donor"]), ["donor1", "donor1", "", ""])
            np.testing.assert_array_equal(data.X.toarray(), [[2, 8], [0, 5], [1, 7], [0, 3]])
            data.write_h5ad(root / "combined.h5ad")
            reread = ad.read_h5ad(root / "combined.h5ad")
            self.assertEqual(reread.uns["sample_inputs"]["B"]["input_path"], "b.csv")

    def test_incompatible_features_or_conflicting_symbols_fail(self) -> None:
        """Reject lossy feature intersections, synthetic padding and annotation conflicts."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "a.csv").write_text("cell_id,A,B\n001,2,8\n", encoding="utf-8")
            (root / "b.csv").write_text("cell_id,A,C\n001,7,1\n", encoding="utf-8")
            sources = [SampleInput(sample_id=name, input_path=name + ".csv", capture_id=name) for name in ("a", "b")]
            with self.assertRaisesRegex(ValueError, "feature IDs differ"):
                prepare_combined_counts([(item, root / item.input_path, None) for item in sources])
            data = ad.AnnData(np.array([[1, 2]]), var=pd.DataFrame({"gene_symbols": ["ONE", "TWO"]}, index=["A", "B"]))
            data.obs_names = ["001"]
            data.write_h5ad(root / "a.h5ad")
            data.var["gene_symbols"] = ["OTHER", "TWO"]
            data.write_h5ad(root / "b.h5ad")
            sources = [SampleInput(sample_id=name, input_path=name + ".h5ad", capture_id=name) for name in ("a", "b")]
            with self.assertRaisesRegex(ValueError, "gene symbols conflict"):
                prepare_combined_counts([(item, root / item.input_path, None) for item in sources])

    def test_input_contracts_and_duplicate_resolved_paths(self) -> None:
        """Require unique identities and one unambiguous input configuration."""
        entry = SampleInput(sample_id="A", input_path="counts.csv", capture_id="library")
        for arguments in ({}, {"input_path": "a.csv", "inputs": [entry]}, {"inputs": [entry, entry]}, {"inputs": [entry], "metadata_path": "global.csv"}, {"inputs": [entry], "mad_scope": "average_mads"}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                RunRequest(**arguments)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "counts.csv").write_text("cell_id,A\n001,2\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "same matrix"):
                prepare_combined_counts([(entry, root / "counts.csv", None), (entry.model_copy(update={"sample_id": "B"}), root / "." / "counts.csv", None)])
            (root / "counts2.csv").write_text("cell_id,A\n001,3\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "same capture"):
                prepare_combined_counts([(entry, root / "counts.csv", None), (entry.model_copy(update={"sample_id": "B"}), root / "counts2.csv", None)])
            data = ad.AnnData(np.ones((2, 3)), obs=pd.DataFrame({"sample": ["A", "A"], "capture": ["lib1", "lib2"]}, index=["001", "002"]))
            data.write_h5ad(root / "captures.h5ad")
            with self.assertRaisesRegex(ValueError, "multiple captures"):
                prepare_combined_counts([(entry, root / "captures.h5ad", None)])

    def test_capture_identity_controls_doublet_groups_independently_of_sample(self) -> None:
        """Score samples from a shared capture together and independent captures separately."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            for name in ("A", "B"):
                (root / (name + ".csv")).write_text(f"cell_id,A,B,C\n{name}001,1,2,3\n{name}002,3,2,1\n{name}003,2,2,2\n{name}004,1,1,1\n", encoding="utf-8")

            def fake_scrublet(data: ad.AnnData, **arguments: object) -> None:
                """Return finite scores and assert each call contains exactly one capture."""
                self.assertEqual(data.obs["capture"].nunique(), 1)
                data.obs["doublet_score"] = np.linspace(0.1, 0.8, data.n_obs)
                data.uns["scrublet"] = {"doublet_scores_sim": np.array([0.1, 0.2, 0.8, 0.9])}

            for shared in (True, False):
                entries = [SampleInput(sample_id=name, input_path=name + ".csv", capture_id="shared" if shared else name) for name in ("A", "B")]
                data = prepare_combined_counts([(item, root / item.input_path, None) for item in entries])
                with patch("scanpy.pp.scrublet", side_effect=fake_scrublet) as scoring, patch("skimage.filters.threshold_minimum", return_value=0.5):
                    scores, result = score_doublets(data, DoubletSettings(mode="score", batch_key="capture"))
                self.assertEqual(scoring.call_count, 1 if shared else 2)
                self.assertEqual(int(scores["doublet_score"].notna().sum()), 8)
                self.assertEqual(len(result["groups"]), 1 if shared else 2)

    def test_multi_sample_workflow_exports_saved_scopes_and_source_identities(self) -> None:
        """Carry both samples through preview/export with exact combined distributions."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            (root / "a.csv").write_text("cell_id,MT-A,B\n001,1,9\n002,8,2\n", encoding="utf-8")
            (root / "b.csv").write_text("cell_id,MT-A,B\n001,2,8\n003,6,4\n", encoding="utf-8")
            entries = [SampleInput(sample_id=name, input_path=name.lower() + ".csv", capture_id="lib_" + name, donor="donor_" + name) for name in ("A", "B")]
            request = RunRequest(inputs=entries, thresholds=Thresholds(max_pct_mt=30), sample_overrides={"B": {"max_pct_mt": 70}})
            run = root / "run"
            run.mkdir()
            write_json(run / "run.json", {"request": request.model_dump(), "qc_engine_version": QC_ENGINE_VERSION, "completed": []})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}):
                for stage in STAGES:
                    if stage != "doublets":
                        run_stage(run, stage)
                manifest = read_json(run / "run.json")
                manifest["completed"] = [stage for stage in STAGES if stage != "doublets"]
                write_json(run / "run.json", manifest)
                population = workspace_population(run, WorkspaceRequest(sample="", settings=request))
                self.assertEqual(int(population["keep"].sum()), 3)
                by_sample = workspace_population(run, WorkspaceRequest(sample="A", settings=request))
                self.assertEqual(int((by_sample["scope"] & by_sample["keep"]).sum()), 1)
                comparison = sample_comparison(run, "", "")
                expression = gene_profile(run, "", "MT-A", "preview", "all")
                self.assertEqual(expression["summary"]["sample_input_cells"], 4)
                self.assertEqual(expression["summary"]["total_raw_counts"], 17)
            output = ad.read_h5ad(run / "export" / "filtered_counts.h5ad")
            self.assertEqual(list(output.obs["sample"]), ["A", "B", "B"])
            self.assertEqual(list(output.obs["original_cell_id"]), ["001", "001", "003"])
            np.testing.assert_array_equal(output.X.toarray(), [[1, 9], [2, 8], [6, 4]])
            report = read_json(run / "preview" / "report.json")
            self.assertEqual(report["combined"]["before"], 4)
            self.assertEqual(report["combined"]["retained"], 3)
            self.assertEqual(report["combined"]["metrics"]["pct_mt"]["before"]["quantiles"]["median"], 40)
            self.assertEqual(sum(report["combined"]["metrics"]["pct_mt"]["before"]["histogram"]["counts"]), 4)
            self.assertEqual(report["samples"]["B"]["retained"], 2)
            self.assertEqual([row["sample"] for row in comparison["rows"]], ["A", "B"])
            self.assertEqual(comparison["samples"][0]["capture"], ["lib_A"])
            self.assertEqual(comparison["samples"][1]["donor"], ["donor_B"])
            self.assertEqual(comparison["samples"][0]["input_path"], "a.csv")
            inputs = read_json(run / "import" / "inputs.json")
            self.assertEqual(len(inputs["sample_inputs"]), 2)
            self.assertEqual(len(inputs["files"]), 2)

    def test_changing_loaded_samples_invalidates_revision_imports(self) -> None:
        """Reuse immutable upstream stages for rule edits but not altered sample inputs."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            entry = SampleInput(sample_id="A", input_path="a.csv", capture_id="libA")
            request = RunRequest(inputs=[entry])
            try:
                with patch.object(manager, "start"):
                    parent = manager.create(request)
                    path = manager.path(parent["id"])
                    for stage in ("import", "metrics"):
                        target = path / stage
                        target.mkdir()
                        (target / "result.txt").write_text(stage, encoding="utf-8")
                        seal_checkpoint(target, stage, environment())
                    parent["completed"] = ["import", "metrics"]
                    manager.save(path, parent)
                    child = manager.create(request.model_copy(update={"mad_scope": "pooled"}), parent["id"])
                    self.assertEqual(child["completed"], ["import", "metrics"])
                    changed = manager.create(request.model_copy(update={"inputs": [entry.model_copy(update={"capture_id": "libB"})]}), parent["id"])
                    self.assertEqual(changed["completed"], [])
            finally:
                manager.shutdown()


    def test_saved_doublet_exclusions_are_scoped_to_each_sample(self) -> None:
        """Keep per-sample doublet impact exact when samples share a capture."""
        data = ad.AnnData(np.ones((4, 2)), obs=pd.DataFrame({"sample": ["A", "A", "B", "B"]}, index=["a", "b", "c", "d"]))
        cells, genes, _ = calculate_metrics(data, "MT-")
        cells["retained"] = [False, True, False, True]
        cells["exclusion_reason"] = ["doublet;", "", "max_counts;doublet;", ""]
        cells["doublet_status"] = "called"
        genes["retained"] = True
        genes["n_cells_after_cell_filter"] = 2
        report = build_report(cells, genes, False)
        self.assertEqual(report["samples"]["A"]["doublet_rule"]["failed_cells"], 1)
        self.assertEqual(report["samples"]["A"]["doublet_rule"]["unique_failures"], 1)
        self.assertEqual(report["samples"]["B"]["doublet_rule"]["unique_failures"], 0)


class MADScopeTests(unittest.TestCase):
    """Distinguish pooled input-cell statistics from per-sample calculations."""

    def test_pooled_mad_uses_every_cell_and_is_not_an_average_of_sample_bounds(self) -> None:
        """Measure exact medians/MADs on unequal sample sizes before resolving bounds."""
        cells = pd.DataFrame({"sample": ["A"] * 3 + ["B"] * 5, "total_counts": [1, 2, 3, 50, 60, 70, 80, 90]})
        summary = {"samples": {"A": {}, "B": {}}, "mt_genes": 0}
        request = RunRequest(input_path="counts.csv", adaptive=["max_counts"], mad_scope="pooled", mad_transform="identity", mad_multiplier=1.0)
        code, policy = build_policy(request, summary, cells)
        plan = validate_code(code, ["A", "B"], request.thresholds, False)
        self.assertEqual(plan["samples"]["A"]["max_counts"], 85)
        self.assertEqual(plan["samples"]["B"]["max_counts"], 85)
        medians = [fact for fact in policy["evidence"].values() if fact["statistic"] == "median"]
        self.assertTrue(all(fact["value"] == 55 and fact["population_cells"] == 8 and fact["population"] == "all_input_cells" for fact in medians))
        per_sample = request.model_copy(update={"mad_scope": "per_sample"})
        code, _ = build_policy(per_sample, summary, cells)
        plan = validate_code(code, ["A", "B"], request.thresholds, False)
        self.assertEqual(plan["samples"]["A"]["max_counts"], 3)
        self.assertEqual(plan["samples"]["B"]["max_counts"], 80)

    def test_local_adaptive_off_and_fixed_exceptions_override_shared_modes(self) -> None:
        """Resolve each exception without silently changing the other sample's rule."""
        cells = pd.DataFrame({"sample": ["A"] * 3 + ["B"] * 3, "total_counts": [1, 2, 3, 100, 110, 120]})
        summary = {"samples": {"A": {}, "B": {}}, "mt_genes": 0}
        for global_value, disabled, adaptive in ((None, ["max_counts"], []), (5.0, [], []), (None, [], ["max_counts"])):
            request = RunRequest(input_path="counts.csv", thresholds=Thresholds(max_counts=global_value), disabled=disabled, adaptive=adaptive, mad_scope="pooled", mad_transform="identity", mad_multiplier=1.0, sample_overrides={"A": {"max_counts": "adaptive"}, "B": {"max_counts": None}})
            code, policy = build_policy(request, summary, cells)
            plan = validate_code(code, ["A", "B"], request.thresholds, False, request.disabled, request.sample_overrides)
            self.assertEqual(plan["samples"]["A"]["max_counts"], 3)
            self.assertIsNone(plan["samples"]["B"]["max_counts"])
            self.assertIn("Per-sample", next(item["rationale"] for item in policy["rationales"] if item["sample"] == "A" and item["parameter"] == "max_counts"))
        with self.assertRaises(ValueError):
            RunRequest(input_path="a.csv", sample_overrides={"A": {"max_counts": "guess"}})
