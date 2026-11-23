"""Durable console events without changes to scientific checkpoints."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from sc_analyst.activity import read_activity, record_activity
from sc_analyst.contracts import RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.storage import environment, read_json, seal_checkpoint, write_json
from sc_analyst.worker import run_stage


class ActivityTests(unittest.TestCase):
    """Preserve concurrent event ordering, historical timestamps and run isolation."""

    def test_concurrent_writers_and_incremental_pages(self) -> None:
        """Retain every worker/coordinator event with unique monotonic cursors."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(record_activity, root, "metrics", "operation", f"Message {index}") for index in range(16)]
                for future in futures:
                    future.result()
            first = read_activity(root, limit=5)
            second = read_activity(root, after=first["cursor"], limit=20)
            events = first["events"] + second["events"]
            self.assertEqual([event["id"] for event in events], list(range(1, 17)))
            self.assertEqual(len({event["message"] for event in events}), 16)
            self.assertTrue(all(event["at"].endswith("+00:00") for event in events))
            self.assertEqual(read_activity(root, after=second["cursor"])["events"], [])

    def test_legacy_timestamps_and_cursor_survive_first_recorded_event(self) -> None:
        """Seed recorded history once without assigning invented processing timestamps."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            write_json(root / "run.json", {"created_at": "2026-01-01T10:00:00+00:00", "events": [{"stage": "import", "event": "started", "at": "2026-01-01T10:01:00+00:00"}, {"stage": "metrics", "event": "checkpoint_saved"}]})
            previous = read_activity(root)
            self.assertIsNone(previous["events"][-1]["at"])
            record_activity(root, "run", "resumed", "Resumed")
            fresh = read_activity(root, previous["cursor"])
            self.assertEqual([row["message"] for row in fresh["events"]], ["Resumed"])
            self.assertEqual(read_activity(root)["events"][1]["at"], "2026-01-01T10:01:00+00:00")

    def test_revision_reuse_and_control_states_are_auditable(self) -> None:
        """Record reuse as reuse rather than pretending scientific work was rerun."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            try:
                with patch.object(manager, "start"):
                    parent = manager.create(RunRequest(input_path="counts.csv"))
                    parent_path = manager.path(parent["id"])
                    stage = parent_path / "import"
                    stage.mkdir()
                    (stage / "result.txt").write_text("unchanged", encoding="utf-8")
                    seal_checkpoint(stage, "import", environment())
                    parent["completed"] = ["import"]
                    manager.save(parent_path, parent)
                    child = manager.create(RunRequest(input_path="counts.csv"), parent["id"])
                events = read_activity(manager.path(child["id"]))["events"]
                self.assertEqual([row["event"] for row in events], ["created", "checkpoint_reused"])
                self.assertIn(parent["id"], events[1]["message"])
                self.assertEqual((stage / "result.txt").read_text(encoding="utf-8"), "unchanged")
                child["status"] = "failed"
                child["error"] = "Example failure"
                manager.save(manager.path(child["id"]), child)
                self.assertEqual(read_activity(manager.path(child["id"]))["events"][-1]["level"], "error")
            finally:
                manager.shutdown()

    def test_import_history_preserves_raw_counts_and_records_no_normalisation(self) -> None:
        """Save true import operations alongside an untouched raw-count checkpoint."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            counts = "cell_id,MT-A,B\n001,1,9\n002,2,8\n"
            (root / "counts.csv").write_text(counts, encoding="utf-8")
            run = root / "run"
            run.mkdir()
            write_json(run / "run.json", {"request": RunRequest(input_path="counts.csv").model_dump(), "events": []})
            with patch.dict("os.environ", {"SC_DATA_ROOT": str(root)}):
                run_stage(run, "import")
            messages = "\n".join(row["message"] for row in read_activity(run)["events"])
            self.assertIn("no expression normalisation or log transformation", messages)
            self.assertIn("Source hashes rechecked successfully", messages)
            self.assertEqual((root / "counts.csv").read_text(encoding="utf-8"), counts)
            self.assertEqual(read_json(run / "import" / "inputs.json")["n_cells"], 2)
