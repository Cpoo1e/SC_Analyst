"""Checks for recovery and revision dependency reuse without launching workers."""

import tempfile
import subprocess
import threading
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sc_analyst.contracts import DoubletSettings, RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.storage import environment, read_json, seal_checkpoint, verify_checkpoint, write_json


class RunTests(unittest.TestCase):
    """Protect durable pause state and immutable revision artifacts."""

    def test_recovered_checkpoints_cannot_skip_review(self) -> None:
        """Honour each safety pause after a worker publishes just before interruption."""
        cases = [("metrics", {}, "Checkpoint saved"), ("doublets", {}, "Doublet scoring"),
                 ("plan", {"requires_review": True}, "recorded warnings"),
                 ("preview", {"empty_result": True}, "no cells or genes")]
        for recovered, payload, reason in cases:
            with self.subTest(stage=recovered), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
                manager = RunManager(Path(directory))
                request = RunRequest(input_path="counts.csv", doublets=DoubletSettings(mode="score"), pause_after_preview=False)
                with patch.object(manager, "start"):
                    manifest = manager.create(request)
                run = manager.path(manifest["id"])
                for stage in ("import", "metrics", "doublets", "plan", "preview"):
                    target = run / stage
                    target.mkdir()
                    write_json(target / ("decision.json" if stage == "plan" else "summary.json"), payload if stage == recovered else {})
                    seal_checkpoint(target, stage, manifest["environment"])
                    if stage == recovered:
                        break
                    manifest["completed"].append(stage)
                manifest.update(status="running", stage=recovered)
                manager.save(run, manifest)
                with patch("sc_analyst.runs.subprocess.Popen") as worker:
                    manager.drive(manifest["id"])
                    worker.assert_not_called()
                saved = manager.get(manifest["id"])
                self.assertEqual(saved["completed"][-1], recovered)
                self.assertEqual(saved["status"], "paused")
                self.assertIn(reason, saved["pause_reason"])

    def test_invalid_stage_cannot_leave_a_partial_revision(self) -> None:
        """Reject unrecorded artifacts, swapped stages and incomplete inventories atomically."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            request = RunRequest(input_path="counts.csv")
            with patch.object(manager, "start"):
                parent = manager.create(request)
                run = manager.path(parent["id"])
                for stage in ("import", "metrics"):
                    target = run / stage
                    target.mkdir()
                    (target / "result.txt").write_text("intact", encoding="utf-8")
                    seal_checkpoint(target, stage, parent["environment"])
                parent["completed"] = ["import", "metrics"]
                manager.save(run, parent)
                marker = run / "metrics" / "checkpoint.json"
                valid = read_json(marker)
                for changes in ({"stage": "import"}, {"files": {}}, {"files": {"other": "missing"}}):
                    write_json(marker, {**valid, **changes})
                    with self.assertRaisesRegex(ValueError, "Checkpoint verification failed"):
                        manager.create(request, parent["id"])
                    self.assertEqual(list(manager.root.iterdir()), [run])
                    self.assertEqual((run / "import" / "result.txt").read_text(), "intact")

    def test_rename_persists_without_changing_scientific_state(self) -> None:
        """Keep identity, request, active status and sealed artifact bytes unchanged."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                original = manager.create(RunRequest(input_path="counts.csv"))
            run = manager.path(original["id"])
            (run / "import").mkdir()
            (run / "import" / "counts.txt").write_text("unchanged", encoding="utf-8")
            seal_checkpoint(run / "import", "import", environment())
            checkpoint = (run / "import" / "checkpoint.json").read_bytes()
            original.update(status="running", stage="metrics", completed=["import"])
            manager.save(run, original)
            renamed = manager.rename(original["id"], "  PBMC donor A  ")
            self.assertEqual(renamed["name"], "PBMC donor A")
            for key in ("id", "request", "environment", "completed", "status", "stage"):
                self.assertEqual(renamed[key], original[key])
            self.assertEqual((run / "import" / "checkpoint.json").read_bytes(), checkpoint)
            self.assertEqual(read_json(run / "run.json")["name"], "PBMC donor A")

    def test_mismatched_manifest_identity_cannot_target_another_history_entry(self) -> None:
        """Reject inconsistent identity metadata before exposing destructive actions."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                run = manager.create(RunRequest(input_path="counts.csv"))
            path = manager.path(run["id"])
            corrupt = {**run, "id": "b" * 32}
            write_json(path / "run.json", corrupt)
            with self.assertRaisesRegex(ValueError, "stored identity"):
                manager.list_runs()
            with self.assertRaisesRegex(ValueError, "stored identity"):
                manager.remove(run["id"])
            self.assertTrue(path.is_dir())

    def test_project_history_keeps_branches_and_separates_new_imports(self) -> None:
        """Trace saved filters by lineage, including after intermediate runs are removed."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            manager = RunManager(root)
            request = RunRequest(input_path="same.csv", adaptive=["max_counts"])
            with patch.object(manager, "start"):
                first = manager.create(request)
                middle = manager.create(request, first["id"])
                child = manager.create(request.model_copy(update={"sample_overrides": {"A": {"max_counts": 35}}}), middle["id"])
                branch = manager.create(request, first["id"])
                manager.create(request)
                changed = manager.create(RunRequest(input_path="other.csv"), first["id"])
            manager.rename(child["id"], "Relaxed A")
            manager.remove(middle["id"])
            saved = RunManager(root).project_history(first["id"])
            self.assertEqual([row["id"] for row in saved], [branch["id"], child["id"], first["id"]])
            self.assertEqual(saved[1]["filters"]["sample_overrides"], {"A": {"max_counts": 35}})
            self.assertEqual(saved[1]["name"], "Relaxed A")
            self.assertFalse(saved[1]["ready"])
            self.assertNotIn("input_path", saved[1]["filters"])
            self.assertEqual(len(manager.project_history(changed["id"])), 1)
            manager.remove(first["id"])
            self.assertEqual(len(manager.project_history(branch["id"])), 2)

    def test_legacy_history_survives_a_deleted_middle_revision(self) -> None:
        """Resolve pre-history manifests and preserve their family when a link is removed."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            request = RunRequest(input_path="same.csv")
            with patch.object(manager, "start"):
                first = manager.create(request)
                middle = manager.create(request, first["id"])
                last = manager.create(request, middle["id"])
                for record in (first, middle, last):
                    del record["project_id"]
                    write_json(manager.path(record["id"]) / "run.json", record)
                new = manager.create(request, last["id"])
            self.assertEqual(new["project_id"], first["id"])
            self.assertEqual(len(manager.project_history(last["id"])), 4)
            manager.remove(middle["id"])
            self.assertEqual(len(manager.project_history(last["id"])), 3)

    def test_removing_parent_preserves_reused_child_checkpoints_and_original_input(self) -> None:
        """Delete only the selected run, leaving linked revision data and sources intact."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            source = root / "counts.csv"
            source.write_text("cell_id,A\n001,2\n", encoding="utf-8")
            manager = RunManager(root / "runs")
            with patch.object(manager, "start"):
                parent = manager.create(RunRequest(input_path=str(source)))
                path = manager.path(parent["id"])
                (path / "import").mkdir()
                (path / "import" / "result.txt").write_text("raw counts", encoding="utf-8")
                seal_checkpoint(path / "import", "import", environment())
                parent["completed"] = ["import"]
                manager.save(path, parent)
                child = manager.create(RunRequest(input_path=str(source)), parent["id"])
            self.assertEqual(manager.remove(parent["id"]), {"removed": True, "cleanup_pending": False})
            self.assertFalse(path.exists())
            self.assertEqual([run["id"] for run in manager.list_runs()], [child["id"]])
            verify_checkpoint(manager.path(child["id"]) / "import")
            self.assertEqual((manager.path(child["id"]) / "import" / "result.txt").read_text(), "raw counts")
            self.assertTrue(source.is_file())

    def test_active_runs_and_referenced_input_files_cannot_be_removed(self) -> None:
        """Block deletion while working or while another run depends on its exports."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                run = manager.create(RunRequest(input_path="source.csv"))
            path = manager.path(run["id"])
            for status in ("running", "pause_requested", "cancelling"):
                run["status"] = status
                manager.save(path, run)
                with self.assertRaisesRegex(ValueError, "Pause or stop"):
                    manager.remove(run["id"])
            run["status"] = "paused"
            manager.save(path, run)
            manager.active = run["id"]
            with self.assertRaisesRegex(ValueError, "Pause or stop"):
                manager.remove(run["id"])
            manager.active = None
            exported = path / "export.csv"
            exported.write_text("cell_id,A\n001,2\n", encoding="utf-8")
            with patch.object(manager, "start"):
                manager.create(RunRequest(input_path=str(exported.resolve())))
            with self.assertRaisesRegex(ValueError, "uses files"):
                manager.remove(run["id"])
            self.assertTrue(exported.is_file())

    def test_locked_removal_is_hidden_and_cleaned_on_restart(self) -> None:
        """Retry residual files without exposing partially removed runs in history."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            manager = RunManager(root)
            with patch.object(manager, "start"):
                run = manager.create(RunRequest(input_path="counts.csv"))
            with patch("sc_analyst.runs.shutil.rmtree", side_effect=PermissionError("file open")):
                result = manager.remove(run["id"])
            self.assertTrue(result["cleanup_pending"])
            self.assertEqual(manager.list_runs(), [])
            self.assertTrue((root / (".deleting-" + run["id"])).is_dir())
            recovered = RunManager(root)
            self.assertEqual(recovered.list_runs(), [])
            self.assertEqual(list(root.iterdir()), [])

    def test_removal_refuses_redirected_roots_and_preserves_external_files(self) -> None:
        """Never recursively delete files through a linked run directory."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            manager = RunManager(root / "runs")
            outside = root / "outside"
            outside.mkdir()
            (outside / "run.json").write_text("{}", encoding="utf-8")
            linked = manager.root / ("a" * 32)
            try:
                linked.symlink_to(outside, target_is_directory=True)
            except OSError:
                if os.name != "nt":
                    self.skipTest("Creating directory symlinks is unavailable.")
                subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"), "/c", "mklink", "/J", str(linked), str(outside)],
                               check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            with self.assertRaisesRegex(ValueError, "Run not found"):
                manager.remove(linked.name)
            self.assertTrue((outside / "run.json").is_file())

    def test_shutdown_reaps_worker_and_joins_driver_without_holding_lock(self) -> None:
        """Allow the driver to save its final state before shutdown returns."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            process = Mock(poll=Mock(return_value=None))
            manager.process = process
            finished = threading.Event()

            def save_shutdown_state() -> None:
                """Model the driver needing its coordinator lock to finish."""
                with manager.lock:
                    finished.set()

            with manager.lock:
                manager.thread = threading.Thread(target=save_shutdown_state)
                manager.thread.start()
            manager.shutdown()
            process.terminate.assert_called_once()
            process.wait.assert_called_once_with(timeout=5)
            self.assertTrue(finished.is_set())
            self.assertFalse(manager.thread.is_alive())
            self.assertTrue(manager.stopping)

    def test_shutdown_kills_worker_that_ignores_termination(self) -> None:
        """Reap an unresponsive worker rather than leaving it behind the app."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            process = Mock(poll=Mock(return_value=None), wait=Mock(side_effect=[subprocess.TimeoutExpired("worker", 5), 0]))
            manager.process = process
            manager.shutdown()
            process.kill.assert_called_once()
            self.assertEqual(process.wait.call_count, 2)

    def test_threshold_revisions_reuse_doublet_scores_but_rate_changes_do_not(self) -> None:
        """Reuse expensive scores only when capture grouping and the scoring rate match."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            request = RunRequest(input_path="counts.csv", doublets=DoubletSettings(mode="score"))
            with patch.object(manager, "start"):
                parent = manager.create(request)
                parent_path = manager.path(parent["id"])
                for stage in ("import", "metrics", "doublets"):
                    target = parent_path / stage
                    target.mkdir()
                    (target / "result.txt").write_text(stage, encoding="utf-8")
                    seal_checkpoint(target, stage, environment())
                parent["completed"] = ["import", "metrics", "doublets"]
                manager.save(parent_path, parent)
                removal = request.model_copy(update={"doublets": DoubletSettings(mode="remove", threshold=0.3)})
                child = manager.create(removal, parent["id"])
                self.assertEqual(child["completed"], ["import", "metrics", "doublets"])
                changed = manager.create(request.model_copy(update={"doublets": DoubletSettings(mode="score", expected_rate=0.1)}), parent["id"])
                self.assertEqual(changed["completed"], ["import", "metrics"])
                disabled = manager.create(request.model_copy(update={"doublets": DoubletSettings()}), parent["id"])
                self.assertEqual(disabled["completed"], ["import", "metrics"])

    def test_doublet_scoring_always_pauses_for_review(self) -> None:
        """Provide a review checkpoint even when ordinary automatic pauses are disabled."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            request = RunRequest(input_path="counts.csv", doublets=DoubletSettings(mode="remove"), pause_after_metrics=False, pause_after_preview=False)
            with patch.object(manager, "start"):
                manifest = manager.create(request)
            run = manager.path(manifest["id"])
            manifest["status"] = "running"
            manager.save(run, manifest)
            manager.active = manifest["id"]

            def complete_stage(arguments: list[str], stdout: int, stderr: int, creationflags: int = 0, stdin: int = 0) -> Mock:
                """Publish immutable fake stages without launching a subprocess."""
                self.assertEqual(stdin, subprocess.DEVNULL)
                stage = arguments[-1]
                target = run / stage
                target.mkdir()
                (target / "result.txt").write_text(stage, encoding="utf-8")
                seal_checkpoint(target, stage, environment())
                return Mock(wait=Mock(return_value=0))

            with patch("sc_analyst.runs.subprocess.Popen", side_effect=complete_stage):
                manager.drive(manifest["id"])
            saved = manager.get(manifest["id"])
            self.assertEqual(saved["completed"], ["import", "metrics", "doublets"])
            self.assertEqual(saved["status"], "paused")
            self.assertIn("Doublet scoring complete", saved["pause_reason"])
            self.assertFalse((run / "plan").exists())

    def test_interrupted_run_recovers_paused(self) -> None:
        """Do not silently restart scientific work after an application restart."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            run = root / ("a" * 32)
            run.mkdir()
            write_json(run / "run.json", {"status": "running", "stage": "metrics"})
            RunManager(root)
            self.assertEqual(read_json(run / "run.json")["status"], "paused")

    def test_revision_reuses_only_compatible_upstream_stages(self) -> None:
        """Prefix edits invalidate measurements but preserve the imported counts."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            request = RunRequest(input_path="counts.csv")
            with patch.object(manager, "start"):
                parent = manager.create(request)
                parent_path = manager.path(parent["id"])
                for stage in ("import", "metrics"):
                    target = parent_path / stage
                    target.mkdir()
                    (target / "result.txt").write_text(stage, encoding="utf-8")
                    seal_checkpoint(target, stage, environment())
                parent["completed"] = ["import", "metrics"]
                manager.save(parent_path, parent)
                child = manager.create(request.model_copy(update={"adaptive": ["min_genes"]}), parent["id"])
                self.assertEqual(child["completed"], ["import", "metrics"])
                self.assertFalse((manager.path(child["id"]) / "plan").exists())
                changed = manager.create(request.model_copy(update={"mt_prefix": "OTHER-"}), parent["id"])
                self.assertEqual(changed["completed"], ["import"])
                self.assertEqual(changed["project_id"], parent["id"])

    def test_context_requests_pause_before_filtering(self) -> None:
        """Pause unsupported adaptive rules and legacy review policies before filtering."""
        for no_filters in (False, True):
            with self.subTest(no_filters=no_filters), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
                manager = RunManager(Path(directory))
                request = RunRequest(input_path="counts.csv", pause_after_metrics=False, pause_after_preview=False)
                with patch.object(manager, "start"):
                    manifest = manager.create(request)
                run = manager.path(manifest["id"])
                manifest["status"] = "running"
                manager.save(run, manifest)
                manager.active = manifest["id"]

                def complete_stage(arguments: list[str], stdout: int, stderr: int, creationflags: int = 0, stdin: int = 0) -> Mock:
                    """Publish a fake completed checkpoint without launching scientific code."""
                    stage = arguments[-1]
                    target = run / stage
                    target.mkdir()
                    if stage == "plan":
                        write_json(target / "decision.json", {"requires_review": True, "no_filters_selected": no_filters})
                    else:
                        (target / "result.txt").write_text(stage, encoding="utf-8")
                    seal_checkpoint(target, stage, environment())
                    return Mock(wait=Mock(return_value=0))

                with patch("sc_analyst.runs.subprocess.Popen", side_effect=complete_stage):
                    manager.drive(manifest["id"])
                saved = manager.get(manifest["id"])
                self.assertEqual(saved["status"], "paused")
                self.assertEqual(saved["completed"], ["import", "metrics", "plan"])
                self.assertFalse((run / "preview").exists())
                self.assertIn("No QC filters will be applied" if no_filters else "recorded warnings", saved["pause_reason"])

    def test_unplanned_legacy_runs_require_explicit_revision(self) -> None:
        """Do not silently reinterpret saved Auto thresholds as disabled filters."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                manifest = manager.create(RunRequest(input_path="counts.csv"))
            manifest.pop("qc_engine_version")
            manager.save(manager.path(manifest["id"]), manifest)
            with self.assertRaisesRegex(ValueError, "Create a revision"), patch("sc_analyst.runs.threading.Thread") as thread:
                manager.start(manifest["id"])
            thread.assert_not_called()

    def test_stale_model_based_requests_cannot_create_new_runs(self) -> None:
        """Reject old cached Auto forms before creating a new analysis directory."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with self.assertRaisesRegex(ValueError, "Refresh the page"):
                manager.create(RunRequest(input_path="counts.csv", model="legacy-model"))
            self.assertEqual(manager.list_runs(), [])

    def test_empty_preview_pauses_even_when_checkpoints_are_disabled(self) -> None:
        """Prevent empty results from advancing to export without a revised policy."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                manifest = manager.create(RunRequest(input_path="counts.csv", pause_after_metrics=False, pause_after_preview=False))
            run = manager.path(manifest["id"])
            manifest["status"] = "running"
            manager.save(run, manifest)
            manager.active = manifest["id"]

            def complete_stage(arguments: list[str], stdout: int, stderr: int, creationflags: int = 0, stdin: int = 0) -> Mock:
                """Publish small fake checkpoints without executing project stages."""
                stage = arguments[-1]
                target = run / stage
                target.mkdir()
                if stage == "plan":
                    write_json(target / "decision.json", {"requires_review": False})
                elif stage == "preview":
                    write_json(target / "summary.json", {"empty_result": True})
                else:
                    (target / "result.txt").write_text(stage, encoding="utf-8")
                seal_checkpoint(target, stage, environment())
                return Mock(wait=Mock(return_value=0))

            with patch("sc_analyst.runs.subprocess.Popen", side_effect=complete_stage):
                manager.drive(manifest["id"])
            saved = manager.get(manifest["id"])
            self.assertEqual(saved["status"], "paused")
            self.assertEqual(saved["completed"], ["import", "metrics", "plan", "preview"])
            self.assertFalse((run / "export").exists())
            with self.assertRaisesRegex(ValueError, "no cells or genes"):
                manager.start(manifest["id"])
