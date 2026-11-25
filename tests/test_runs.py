"""Checks for recovery and revision dependency reuse without launching workers."""

import tempfile
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sc_analyst.contracts import DoubletSettings, RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.storage import environment, read_json, seal_checkpoint, write_json


class RunTests(unittest.TestCase):
    """Protect durable pause state and immutable revision artifacts."""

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
        """Parameter edits reuse counts and metrics while prefix edits invalidate them."""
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
                self.assertEqual(changed["completed"], [])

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
