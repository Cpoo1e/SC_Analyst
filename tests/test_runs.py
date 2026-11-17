"""Checks for recovery and revision dependency reuse without launching workers."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sc_analyst.contracts import RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.storage import environment, read_json, seal_checkpoint, write_json


class RunTests(unittest.TestCase):
    """Protect durable pause state and immutable revision artifacts."""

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
                child = manager.create(request.model_copy(update={"model": "local-model"}), parent["id"])
                self.assertEqual(child["completed"], ["import", "metrics"])
                self.assertFalse((manager.path(child["id"]) / "plan").exists())
                changed = manager.create(request.model_copy(update={"mt_prefix": "OTHER-"}), parent["id"])
                self.assertEqual(changed["completed"], [])

    def test_context_requests_pause_before_filtering(self) -> None:
        """Pause unresolved and no-filter policies with explicit reasons before filtering."""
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

                def complete_stage(arguments: list[str], stdout: int, stderr: int) -> Mock:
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
                self.assertIn("No QC filters were selected" if no_filters else "specific unresolved decisions", saved["pause_reason"])
