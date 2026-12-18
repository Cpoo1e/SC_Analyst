"""Separate web-framework provenance from scientific checkpoint compatibility."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sc_analyst.contracts import RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.storage import read_json, seal_checkpoint, verify_checkpoint, write_json


class CheckpointCompatibilityTests(unittest.TestCase):
    """Allow FastAPI changes while preserving scientific and artifact integrity checks."""

    def test_failed_json_write_preserves_original_and_removes_temporary_file(self) -> None:
        """A failed atomic save must leave neither corrupt state nor partial files."""
        target = self.root / "state.json"
        write_json(target, {"original": True})
        with self.assertRaises(ValueError):
            write_json(target, {"invalid": float("nan")})
        self.assertEqual(read_json(target), {"original": True})
        self.assertEqual(list(self.root.glob("state.json.*.tmp")), [])

    def setUp(self) -> None:
        """Seal a repository-local fixture with the versions from an earlier run."""
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.artifact = self.root / "result.txt"
        self.artifact.write_text("original", encoding="utf-8")
        self.recorded = {"sc_analyst": "0.1.0", "python": "3.12.16", "anndata": "0.12.19",
                         "numpy": "2.5.5", "pandas": "2.3.3", "scipy": "1.18.1", "h5py": "3.16.0",
                         "scanpy": "1.11.5", "scikit-learn": "1.9.1", "scikit-image": "0.26.0", "fastapi": "0.163.1"}
        seal_checkpoint(self.root, "metrics", self.recorded)

    def test_fastapi_change_preserves_checkpoint_and_artifact_bytes(self) -> None:
        """Permit the observed FastAPI patch upgrade without rewriting saved provenance."""
        checkpoint = self.root / "checkpoint.json"
        before = checkpoint.read_bytes()
        current = {**self.recorded, "fastapi": "0.163.2"}
        with patch("sc_analyst.storage.environment", return_value=current):
            verify_checkpoint(self.root)
        self.assertEqual(checkpoint.read_bytes(), before)
        self.assertEqual(self.artifact.read_text(encoding="utf-8"), "original")
        self.assertEqual(read_json(checkpoint)["environment"]["fastapi"], "0.163.1")

    def test_analysis_version_changes_remain_blocked(self) -> None:
        """Reject scientific package and Python mismatches even across UI releases."""
        for name in self.recorded.keys() - {"fastapi", "sc_analyst"}:
            current = {**self.recorded, name: "changed", "fastapi": "0.163.2"}
            with self.subTest(package=name), patch("sc_analyst.storage.environment", return_value=current):
                with self.assertRaises(ValueError) as error:
                    verify_checkpoint(self.root)
                self.assertIn(f"{name}: {self.recorded[name]} -> changed", str(error.exception))

    def test_compatible_app_update_preserves_scientific_checks(self) -> None:
        """Accept display version changes and reject unknown checkpoint contracts."""
        marker = self.root / "checkpoint.json"
        original = read_json(marker)
        with patch("sc_analyst.storage.environment", return_value={**self.recorded, "sc_analyst": "next"}):
            verify_checkpoint(self.root)
            for field in ("engine", "format", "template"):
                changed = {**original["compatibility"], field: "unknown"}
                write_json(marker, {**original, "compatibility": changed})
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "format or QC"):
                    verify_checkpoint(self.root)

    def test_beta_one_upgrade_requires_matching_run_metadata(self) -> None:
        """Verify a legacy checkpoint without changing the saved parent."""
        stage = self.root / "metrics"
        stage.mkdir()
        (stage / "original").write_bytes(b"counts")
        seal_checkpoint(stage, "metrics", {**self.recorded, "sc_analyst": "0.2.0-beta.1"})
        marker = stage / "checkpoint.json"
        saved = read_json(marker)
        saved.pop("compatibility")
        write_json(marker, saved)
        with patch("sc_analyst.storage.environment", return_value={**self.recorded, "sc_analyst": "0.2.0-beta.3"}):
            write_json(self.root / "run.json", {"qc_engine_version": "qc_rules_v1", "template_version": "qc_v2"})
            verify_checkpoint(stage)
            self.assertEqual(read_json(marker), saved)
            write_json(self.root / "run.json", {"qc_engine_version": "unknown"})
            with self.assertRaisesRegex(ValueError, "sc_analyst"):
                verify_checkpoint(stage)

    def test_corruption_is_rejected_despite_fastapi_change(self) -> None:
        """Keep artifact hash checks active when the web framework version differs."""
        self.artifact.write_text("changed", encoding="utf-8")
        with patch("sc_analyst.storage.environment", return_value={**self.recorded, "fastapi": "0.163.2"}):
            with self.assertRaisesRegex(ValueError, "Checkpoint verification failed: result.txt"):
                verify_checkpoint(self.root)

    def test_missing_analysis_dependency_is_reported(self) -> None:
        """Identify a recorded package that is absent from the current environment."""
        current = {name: value for name, value in self.recorded.items() if name != "numpy"}
        with patch("sc_analyst.storage.environment", return_value=current):
            with self.assertRaisesRegex(ValueError, "numpy: 2.5.5 -> not installed"):
                verify_checkpoint(self.root)

    def test_new_optional_packages_do_not_invalidate_legacy_checkpoints(self) -> None:
        """Preserve compatibility for checkpoints created before doublet packages existed."""
        checkpoint = self.root / "checkpoint.json"
        legacy = read_json(checkpoint)
        for name in ("scanpy", "scikit-learn", "scikit-image"):
            legacy["environment"].pop(name)
        write_json(checkpoint, legacy)
        with patch("sc_analyst.storage.environment", return_value={**self.recorded, "fastapi": "0.163.2"}):
            verify_checkpoint(self.root)

    def test_revision_reuses_verified_import_after_fastapi_upgrade(self) -> None:
        """Reuse an older import in a new revision while leaving its parent untouched."""
        manager = RunManager(self.root / "runs")
        request = RunRequest(input_path="counts.csv")
        current = {**self.recorded, "fastapi": "0.163.2"}
        with patch.object(manager, "start"):
            with patch("sc_analyst.runs.environment", return_value=self.recorded):
                parent = manager.create(request)
            parent_path = manager.path(parent["id"])
            imported = parent_path / "import"
            imported.mkdir()
            (imported / "result.txt").write_text("original", encoding="utf-8")
            seal_checkpoint(imported, "import", self.recorded)
            parent["completed"] = ["import"]
            manager.save(parent_path, parent)
            parent_manifest = (parent_path / "run.json").read_bytes()
            checkpoint = (imported / "checkpoint.json").read_bytes()
            with patch("sc_analyst.runs.environment", return_value=current), patch("sc_analyst.storage.environment", return_value=current):
                child = manager.create(request, parent["id"])
        self.assertEqual(child["completed"], ["import"])
        self.assertEqual(child["environment"]["fastapi"], "0.163.2")
        self.assertEqual((parent_path / "run.json").read_bytes(), parent_manifest)
        self.assertEqual((imported / "checkpoint.json").read_bytes(), checkpoint)
        self.assertEqual((manager.path(child["id"]) / "import" / "checkpoint.json").read_bytes(), checkpoint)
