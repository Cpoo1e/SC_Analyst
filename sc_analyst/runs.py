"""Coordinate scientific subprocesses with durable stage-boundary pause and resume."""

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sc_analyst.contracts import DoubletSettings, INPUT_FIELDS, QC_ENGINE_VERSION, RunRequest, RunRename, TEMPLATE_VERSION
from sc_analyst.activity import record_activity
from sc_analyst.storage import STAGES, environment, now, read_json, verify_checkpoint, write_json


class RunManager:
    """Own local run manifests and a single scientific job at a time."""

    def __init__(self, root: Path) -> None:
        """Recover interrupted jobs without restarting analysis automatically."""
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active: str | None = None
        self.process: subprocess.Popen[bytes] | None = None
        self.thread: threading.Thread | None = None
        self.stopping = False
        for pending in self.root.glob(".deleting-*"):
            self._purge_removed(pending)
        for path in self._run_paths():
            manifest = read_json(path / "run.json")
            if manifest["status"] in {"running", "pause_requested", "cancelling"}:
                manifest.update(status="paused", stage=None, pause_reason="Application restarted; resume from the last verified checkpoint.")
                self.save(path, manifest)

    def _run_paths(self) -> list[Path]:
        """List real UUID directories, excluding pending removals and redirected paths."""
        return [path for path in self.root.iterdir() if len(path.name) == 32 and all(character in "0123456789abcdef" for character in path.name)
                and not path.is_symlink() and not path.is_junction() and (path / "run.json").is_file()]

    def _purge_removed(self, path: Path) -> bool:
        """Remove only a confined tombstone; retry locked files on the next startup."""
        identifier = path.name.removeprefix(".deleting-")
        if path.parent != self.root or not path.name.startswith(".deleting-") or len(identifier) != 32 or any(character not in "0123456789abcdef" for character in identifier):
            return False
        try:
            if path.is_symlink() or path.is_junction() or path.resolve().parent != self.root:
                return False
            for directory, directories, files in os.walk(path, followlinks=False):
                if any((Path(directory) / name).is_symlink() or (Path(directory) / name).is_junction() for name in directories + files):
                    return False
            shutil.rmtree(path)
        except OSError:
            return False
        return True

    def path(self, run_id: str) -> Path:
        """Resolve only application-created run identifiers."""
        if len(run_id) != 32 or any(character not in "0123456789abcdef" for character in run_id):
            raise ValueError("Invalid run identifier.")
        path = self.root / run_id
        if path.is_symlink() or path.is_junction() or path.resolve().parent != self.root or not (path / "run.json").is_file():
            raise ValueError("Run not found.")
        return path

    def save(self, path: Path, manifest: dict[str, Any]) -> None:
        """Persist state and timestamped activity without changing scientific artifacts."""
        previous = read_json(path / "run.json") if (path / "run.json").exists() else None
        manifest["updated_at"] = now()
        if previous is None:
            record_activity(path, "run", "created", "Analysis created" + (f" as a revision of {manifest['parent_id']}." if manifest.get("parent_id") else "."), at=manifest.get("created_at"))
        for event in manifest.get("events", [])[len(previous.get("events", [])) if previous else 0:]:
            record_activity(path, event.get("stage") or "run", event["event"], event.get("message") or event["event"].replace("_", " "), at=event.get("at"))
        if previous and previous["status"] != manifest["status"]:
            message = manifest.get("error") if manifest["status"] == "failed" else manifest.get("pause_reason") if manifest["status"] == "paused" else None
            record_activity(path, manifest.get("stage") or "run", manifest["status"], message or manifest["status"].replace("_", " "), "error" if manifest["status"] == "failed" else "info", at=manifest["updated_at"])
        write_json(path / "run.json", manifest)

    def get(self, run_id: str) -> dict[str, Any]:
        """Read a consistent run snapshot."""
        with self.lock:
            manifest = read_json(self.path(run_id) / "run.json")
            if manifest.get("id") != run_id:
                raise ValueError("Run metadata does not match its stored identity. Restore the run record before changing it.")
            return manifest

    def list_runs(self) -> list[dict[str, Any]]:
        """List saved runs newest first without exposing large result tables."""
        with self.lock:
            return sorted((self.get(path.name) for path in self._run_paths()), key=lambda item: item["created_at"], reverse=True)

    @staticmethod
    def _same_inputs(first: dict[str, Any], second: dict[str, Any]) -> bool:
        """Keep revisions using different data or metric definitions separate."""
        return all(first.get(key, [] if key == "inputs" else None) == second.get(key, [] if key == "inputs" else None)
                   for key in INPUT_FIELDS)

    @staticmethod
    def _project_ids(runs: list[dict[str, Any]]) -> dict[str, str]:
        """Resolve legacy parent chains without grouping independent imports by filename."""
        records = {run["id"]: run for run in runs}
        projects = {run["id"]: run["project_id"] for run in runs if run.get("project_id")}
        for identifier in records:
            current = identifier
            visited: set[str] = set()
            while current not in projects:
                if current in visited:
                    raise ValueError("Circular revision history in saved runs.")
                visited.add(current)
                record = records[current]
                parent = record.get("parent_id")
                if not parent or parent not in records:
                    current = parent or current
                    break
                if not RunManager._same_inputs(record["request"], records[parent]["request"]):
                    break
                current = parent
            if visited:
                projects.update(dict.fromkeys(visited, projects.get(current, current)))
        return projects

    def project_history(self, run_id: str) -> list[dict[str, Any]]:
        """Return this analysis and its branches without reading matrices or changing runs."""
        with self.lock:
            self.path(run_id)
            runs = self.list_runs()
            projects = self._project_ids(runs)
            history = []
            for run in runs:
                if projects[run["id"]] != projects[run_id]:
                    continue
                entry = {key: run.get(key) for key in ("id", "name", "parent_id", "created_at", "status")}
                entry["ready"] = "plan" in run["completed"]
                entry["filters"] = {key: run["request"].get(key) for key in (
                    "thresholds", "adaptive", "mad_scope", "mad_multiplier", "mad_transform", "sample_overrides", "doublets")}
                if "preview" in run["completed"]:
                    summary = read_json(self.path(run["id"]) / "preview" / "summary.json")
                    entry.update({key: summary.get(key) for key in ("cells_before", "cells_retained")})
                history.append(entry)
            return history

    def rename(self, run_id: str, name: str) -> dict[str, Any]:
        """Atomically rename the latest manifest while preserving checkpoints and progress."""
        name = RunRename(name=name).name
        with self.lock:
            path = self.path(run_id)
            manifest = self.get(run_id)
            manifest["name"] = name
            self.save(path, manifest)
            return manifest

    def remove(self, run_id: str) -> dict[str, bool]:
        """Detach an inactive run atomically, then delete only its own stored files."""
        with self.lock:
            path = self.path(run_id)
            manifest = self.get(run_id)
            if self.active == run_id or manifest["status"] in {"running", "pause_requested", "cancelling"}:
                raise ValueError("Pause or stop this run before removing it.")
            runs = self.list_runs()
            for other in runs:
                if other["id"] == run_id:
                    continue
                request = other["request"]
                for source in request.get("inputs") or [request]:
                    for field in ("input_path", "metadata_path"):
                        value = source.get(field)
                        if not value:
                            continue
                        selected = Path(value)
                        if not selected.is_absolute():
                            relative = str(value).replace("\\", "/")
                            data_root = Path(os.environ.get("SC_DATA_ROOT", "data")).resolve()
                            public = relative == "public" or relative.startswith("public/")
                            selected = (Path(os.environ.get("SC_DOWNLOAD_ROOT", str(data_root / "public"))) / relative[7:]) if public else data_root / relative
                        if selected.resolve().is_relative_to(path):
                            raise ValueError("Another run uses files from this run as inputs. Keep this run or remove the dependent run first.")
            pending = self.root / (".deleting-" + run_id)
            if pending.exists() or pending.is_symlink() or pending.is_junction() or pending.resolve().parent != self.root:
                raise ValueError("This run has an unfinished removal. Restart the app before trying again.")
            legacy_children = [run for run in runs if run.get("parent_id") == run_id and not run.get("project_id")]
            if legacy_children:
                projects = self._project_ids(runs)
                for child in legacy_children:
                    child["project_id"] = projects[child["id"]]
                    write_json(self.path(child["id"]) / "run.json", child)
            try:
                path.rename(pending)
            except OSError as error:
                raise ValueError("Run files are currently in use. Wait for pending inspections to finish and try again.") from error
            return {"removed": True, "cleanup_pending": not self._purge_removed(pending)}

    def create(self, request: RunRequest, parent_id: str | None = None) -> dict[str, Any]:
        """Create a revision, reusing compatible immutable import and metric artifacts."""
        if request.model is not None:
            raise ValueError("New QC runs do not use model-based Auto settings. Refresh the page and choose explicit rules; local advice is separate.")
        with self.lock:
            if self.active is not None or self.stopping:
                raise ValueError("Pause or finish the active analysis before starting another run.")
            run_id = uuid4().hex
            manifest: dict[str, Any] = {"id": run_id, "parent_id": parent_id, "created_at": now(), "request": request.model_dump(), "template_version": TEMPLATE_VERSION, "qc_engine_version": QC_ENGINE_VERSION, "environment": environment(), "status": "paused", "stage": None, "completed": [], "error": None, "pause_reason": None, "events": []}
            manifest["project_id"] = run_id
            with TemporaryDirectory(dir=self.root) as staging:
                path = Path(staging) / run_id
                path.mkdir()
                if parent_id:
                    self._reuse_checkpoints(path, manifest, request, parent_id)
                self.save(path, manifest)
                path.rename(self.root / run_id)
            self.start(run_id)
            return self.get(run_id)

    def _reuse_checkpoints(self, path: Path, manifest: dict[str, Any], request: RunRequest, parent_id: str) -> None:
        """Copy only compatible verified stages into an unpublished revision."""
        original = self.get(parent_id)
        if not self._same_inputs(original["request"], manifest["request"]):
            return
        manifest["project_id"] = original.get("project_id") or self._project_ids(self.list_runs())[parent_id]
        parent = self.path(parent_id)
        for stage in ("import", "metrics", "doublets"):
            if stage not in original["completed"]:
                break
            if stage == "doublets":
                previous = DoubletSettings.model_validate(original["request"].get("doublets", {}))
                current = request.doublets
                if "off" in (current.mode, previous.mode) or (previous.batch_key, previous.expected_rate) != (current.batch_key, current.expected_rate):
                    break
            verify_checkpoint(parent / stage)
            target = path / stage
            target.mkdir()
            for file in (parent / stage).iterdir():
                try:
                    os.link(file, target / file.name)
                except OSError:
                    shutil.copy2(file, target / file.name)
            manifest["completed"].append(stage)
            manifest["events"].append({"stage": stage, "event": "checkpoint_reused", "at": now(), "message": f"Reused verified {stage} checkpoint from {parent_id}; this stage was not rerun."})

    def start(self, run_id: str) -> None:
        """Resume a paused or failed run without changing its original parameters."""
        with self.lock:
            if self.active is not None or self.stopping:
                raise ValueError("Another job is active or the application is stopping.")
            path = self.path(run_id)
            manifest = read_json(path / "run.json")
            if manifest["status"] not in {"paused", "failed"}:
                raise ValueError("Only paused or failed jobs can resume; revise completed jobs.")
            if manifest.get("qc_engine_version") != QC_ENGINE_VERSION and "plan" not in manifest["completed"]:
                raise ValueError("This run uses the retired QC workflow. Create a revision to choose explicit QC settings.")
            if "preview" in manifest["completed"] and read_json(path / "preview" / "summary.json").get("empty_result"):
                raise ValueError("These filters leave no cells or genes. Create a revision before exporting.")
            manifest.update(status="running", error=None, pause_reason=None)
            self.save(path, manifest)
            self.active = run_id
            self.thread = threading.Thread(target=self.drive, args=(run_id,), daemon=True)
            self.thread.start()

    def control(self, run_id: str, action: str) -> dict[str, Any]:
        """Request a safe pause or terminate the active scientific process."""
        with self.lock:
            if action == "resume":
                self.start(run_id)
                return self.get(run_id)
            path = self.path(run_id)
            manifest = read_json(path / "run.json")
            if run_id != self.active or manifest["status"] not in {"running", "pause_requested"}:
                raise ValueError("This job is not active.")
            if action == "pause":
                manifest["status"] = "pause_requested"
            elif action == "cancel":
                manifest["status"] = "cancelling"
                if self.process:
                    self.process.terminate()
            else:
                raise ValueError("Unknown run action.")
            self.save(path, manifest)
            return manifest

    def _finish_stage(self, path: Path, stage: str, recovered: bool) -> bool:
        """Apply the same review gates to newly published and recovered checkpoints."""
        manifest = read_json(path / "run.json")
        if stage in manifest["completed"]:
            return False
        manifest["completed"].append(stage)
        event = {"stage": stage, "event": "checkpoint_recovered" if recovered else "checkpoint_saved", "at": now()}
        if recovered:
            event["message"] = f"Verified an existing {stage} checkpoint after interruption; this stage was not rerun."
        manifest["events"].append(event)
        request = manifest["request"]
        reason = None
        if manifest["status"] == "cancelling":
            manifest.update(status="cancelled", stage=None)
        elif stage == "doublets":
            reason = "Doublet scoring complete. Build QC rules to review library scores, thresholds and unassessed cells."
        elif stage == "preview" and read_json(path / "preview" / "summary.json").get("empty_result"):
            reason = "These filters leave no cells or genes. Create a revision before exporting."
        elif stage == "plan":
            decision = read_json(path / "plan" / "decision.json")
            if decision.get("requires_review"):
                reason = ("No QC filters will be applied. Continuing retains all cells and genes; create a revision to change the policy."
                          if decision.get("no_filters_selected") else
                          "The QC policy needs review. Check its recorded warnings or legacy questions; revise settings to change the policy.")
        if stage != "export" and manifest["status"] != "cancelled":
            if self.stopping or manifest["status"] == "pause_requested" or request.get("pause_after_" + stage):
                reason = reason or f"Checkpoint saved after {stage}."
            if reason:
                manifest.update(status="paused", stage=None, pause_reason=reason)
        self.save(path, manifest)
        return manifest["status"] in {"paused", "cancelled"}

    def drive(self, run_id: str) -> None:
        """Advance verified stages, preserving every successful checkpoint."""
        path = self.path(run_id)
        try:
            for stage in STAGES:
                if stage == "doublets" and read_json(path / "run.json")["request"].get("doublets", {}).get("mode", "off") == "off":
                    continue
                if (path / stage).exists():
                    verify_checkpoint(path / stage)
                    with self.lock:
                        if self._finish_stage(path, stage, recovered=True):
                            return
                    continue
                with self.lock:
                    manifest = read_json(path / "run.json")
                    if self.stopping or manifest["status"] == "pause_requested":
                        manifest.update(status="paused", stage=None, pause_reason="Paused at a saved stage boundary.")
                        self.save(path, manifest)
                        return
                    if manifest["status"] == "cancelling":
                        manifest.update(status="cancelled", stage=None)
                        self.save(path, manifest)
                        return
                    manifest["stage"] = stage
                    manifest["events"].append({"stage": stage, "event": "started", "at": now()})
                    self.save(path, manifest)
                    write_json(path / "failure.json", {})
                    self.process = subprocess.Popen([sys.executable, "-m", "sc_analyst.worker", str(path), stage], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                    process = self.process
                return_code = process.wait()
                with self.lock:
                    self.process = None
                    manifest = read_json(path / "run.json")
                    if manifest["status"] == "cancelling":
                        manifest.update(status="cancelled", stage=None)
                        self.save(path, manifest)
                        return
                    if self.stopping:
                        manifest.update(status="paused", stage=None, pause_reason="Application stopped; completed checkpoints are preserved.")
                        self.save(path, manifest)
                        return
                    if return_code:
                        failure = read_json(path / "failure.json")
                        raise ValueError(failure.get("message", "Scientific worker stopped unexpectedly; check available memory and disk space."))
                verify_checkpoint(path / stage)
                with self.lock:
                    if self._finish_stage(path, stage, recovered=False):
                        return
            with self.lock:
                manifest = read_json(path / "run.json")
                manifest.update(status="completed", stage=None)
                self.save(path, manifest)
        except Exception as error:
            with self.lock:
                manifest = read_json(path / "run.json")
                manifest.update(status="failed", error=str(error))
                self.save(path, manifest)
        finally:
            with self.lock:
                self.active = None

    def shutdown(self) -> None:
        """Reap the worker and let its coordinator save state before exiting."""
        with self.lock:
            self.stopping = True
            process, thread = self.process, self.thread
            if process and process.poll() is None:
                process.terminate()
        if process:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=5)
