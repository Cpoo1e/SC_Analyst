"""Coordinate scientific subprocesses with durable stage-boundary pause and resume."""

import os
import re
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from sc_analyst.contracts import DoubletSettings, INPUT_FIELDS, QC_ENGINE_VERSION, RunRequest, RunRename, TEMPLATE_VERSION
from sc_analyst.activity import record_activity
from sc_analyst.projects import Project, STATISTICS
from sc_analyst.storage import STAGES, environment, now, read_json, verify_checkpoint, write_json


class RunManager:
    """Own local run manifests and a single scientific job at a time."""

    def __init__(self, root: Path) -> None:
        """Recover interrupted jobs without restarting analysis automatically."""
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.active: str | None = None
        self.exporting: str | None = None
        self.process: subprocess.Popen[bytes] | None = None
        self.thread: threading.Thread | None = None
        self.stopping = False
        for pending in self.root.glob(".detaching-*"):
            if re.fullmatch(r"\.detaching-[a-f0-9]{32}", pending.name):
                self._restore(pending)
        for pending in self.root.glob(".sc-export-*"):
            if re.fullmatch(r"\.sc-export-[a-z0-9_]{8}", pending.name) and pending.is_dir() and not pending.is_symlink() and not pending.is_junction():
                with suppress(OSError):
                    for name in ("filtered_counts.h5ad", "failure.json"):
                        (pending / name).unlink(missing_ok=True)
                    pending.rmdir()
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

    def prepare_matrix(self, run_id: str) -> TemporaryDirectory[str]:
        """Rebuild one verified download in a disposable directory outside sealed checkpoints."""
        with self.lock:
            run = self.path(run_id)
            if self.exporting or self.active or self.stopping:
                raise ValueError("Wait for the current analysis or matrix export to finish.")
            directory = TemporaryDirectory(dir=self.root, prefix=".sc-export-")
            self.exporting = run_id
        try:
            result = subprocess.run([sys.executable, "-m", "sc_analyst.worker", str(run), "download", directory.name],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            if result.returncode:
                failure = Path(directory.name) / "failure.json"
                raise ValueError(read_json(failure)["message"] if failure.exists() else "Export failed. Check memory and free disk space.")
            return directory
        except Exception:
            directory.cleanup()
            raise
        finally:
            with self.lock:
                self.exporting = None

    @staticmethod
    def same_inputs(first: dict[str, Any], second: dict[str, Any]) -> bool:
        """Identify the same imported counts independently of QC metric settings."""
        return all(first.get(key, [] if key == "inputs" else None) == second.get(key, [] if key == "inputs" else None)
                   for key in INPUT_FIELDS if key != "mt_prefix")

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
                if not RunManager.same_inputs(record["request"], records[parent]["request"]):
                    break
                current = parent
            if visited:
                projects.update(dict.fromkeys(visited, projects.get(current, current)))
        return projects

    def projects(self) -> dict[str, Project]:
        """Build the catalogue from durable manifests, including legacy branches."""
        with self.lock:
            runs = self.list_runs()
            projects = self._project_ids(runs)
            groups: dict[str, list[dict[str, Any]]] = {}
            for run in runs:
                groups.setdefault(projects[run["id"]], []).append(run)
            return {key: Project(self.root, key, versions) for key, versions in groups.items()}

    def project_for_run(self, run_id: str) -> Project:
        """Look up a version's family even if its original parent was removed."""
        self.path(run_id)
        for project in self.projects().values():
            if any(run["id"] == run_id for run in project.versions):
                return project
        raise ValueError("Run not found.")

    def project_history(self, run_id: str) -> list[dict[str, Any]]:
        """Return this version and all its branches."""
        with self.lock:
            return self.project_for_run(run_id).history()

    def rename_project(self, project_id: str, name: str) -> dict[str, Any]:
        """Rename a dataset without changing version labels."""
        with self.lock:
            project = self.projects().get(project_id)
            if not project:
                raise ValueError("Project not found.")
            project.update(name=RunRename(name=name).name)
            return project.summary()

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
        """Remove one inactive version while preserving sibling identities and numbering."""
        with self.lock:
            project = self.project_for_run(run_id)
            return self._detach(project, {run_id}, run_id)

    def remove_project(self, project_id: str, latest_id: str, version_count: int) -> dict[str, bool]:
        """Reject stale confirmations and remove a whole project in one transaction."""
        with self.lock:
            project = self.projects().get(project_id)
            if not project or project.versions[0]["id"] != latest_id or len(project.versions) != version_count:
                raise ValueError("Project history changed. Refresh and confirm removal again.")
            return self._detach(project, {run["id"] for run in project.versions}, uuid4().hex)

    def _restore(self, staging: Path) -> None:
        """Roll back a partially detached project without overwriting live data."""
        if staging.is_symlink() or staging.is_junction() or not staging.is_dir():
            raise ValueError("Invalid project removal directory.")
        for item in staging.iterdir():
            target = self.root / item.name
            if (not re.fullmatch(r"[a-f0-9]{32}|\.project-[a-f0-9]{32}\.json", item.name)
                    or item.is_symlink() or item.is_junction() or target.exists() or target.is_symlink()):
                raise ValueError("Cannot safely restore the interrupted project removal.")
            item.rename(target)
        staging.rmdir()

    def _detach(self, project: Project, selected_ids: set[str], token: str) -> dict[str, bool]:
        """Check all dependencies before committing a reversible group of moves."""
        paths = [self.path(identifier) for identifier in selected_ids]
        for other in self.list_runs():
            if other["id"] in selected_ids:
                if other["id"] in (self.active, self.exporting) or other["status"] in {"running", "pause_requested", "cancelling"}:
                    raise ValueError("Pause or stop this run before removing it.")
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
                    resolved = selected.resolve()
                    if resolved != self.root and resolved.is_relative_to(self.root) and resolved.relative_to(self.root).parts[0] in selected_ids:
                        raise ValueError("Another run uses files from this run as inputs. Keep this run or remove the dependent run first.")
        if len(selected_ids) < len(project.versions):
            project.update(last_version=project.next_version - 1, name=project.summary()["name"])
            for run in project.versions:
                if run["id"] not in selected_ids and (not run.get("project_id") or "version" not in self.get(run["id"])):
                    run["project_id"] = project.id
                    write_json(self.path(run["id"]) / "run.json", run)
        elif project.path.exists():
            paths.append(project.path)
        staging = self.root / (".detaching-" + token)
        pending = self.root / (".deleting-" + token)
        if pending.exists() or pending.is_symlink() or pending.is_junction():
            raise ValueError("Unfinished removal. Restart the app before trying again.")
        staging.mkdir()
        try:
            for path in paths:
                path.rename(staging / path.name)
            staging.rename(pending)
        except OSError as error:
            self._restore(staging)
            raise ValueError("Run files are currently in use. Wait for inspections to finish and try again.") from error
        return {"removed": True, "cleanup_pending": not self._purge_removed(pending)}

    def create(self, request: RunRequest, parent_id: str | None = None) -> dict[str, Any]:
        """Create a revision, reusing compatible immutable import and metric artifacts."""
        if request.model is not None:
            raise ValueError("New QC runs do not use model-based Auto settings. Refresh the page and choose explicit rules; local advice is separate.")
        with self.lock:
            if self.active is not None or self.exporting or self.stopping:
                raise ValueError("Pause or finish the active analysis before starting another run.")
            run_id = uuid4().hex
            manifest: dict[str, Any] = {"id": run_id, "parent_id": parent_id, "created_at": now(), "request": request.model_dump(), "template_version": TEMPLATE_VERSION, "qc_engine_version": QC_ENGINE_VERSION, "environment": environment(), "status": "paused", "stage": None, "completed": [], "error": None, "pause_reason": None, "events": []}
            manifest.update(project_id=run_id, version=1, operation="qc", snapshot_format=1, dataset_id=run_id)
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
        """Link compatible verified stages into an unpublished revision."""
        original = self.get(parent_id)
        if not self.same_inputs(original["request"], manifest["request"]):
            manifest["parent_id"] = None
            return
        project = self.project_for_run(parent_id)
        manifest.update(project_id=project.id, version=project.next_version,
                        dataset_id=original.get("dataset_id", project.id) if "import" in original["completed"] else manifest["id"])
        parent = self.path(parent_id)
        for stage in ("import", "metrics", "doublets"):
            if stage not in original["completed"]:
                break
            if stage == "metrics" and request.mt_prefix != original["request"].get("mt_prefix"):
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
                except OSError as error:
                    raise ValueError("Cannot share this checkpoint. Use project storage with hard-link support. No matrix was copied.") from error
            manifest["completed"].append(stage)
            manifest["events"].append({"stage": stage, "event": "checkpoint_reused", "at": now(), "message": f"Reused verified {stage} checkpoint from {parent_id}; this stage was not rerun."})

    def start(self, run_id: str) -> None:
        """Resume a paused or failed run without changing its original parameters."""
        with self.lock:
            if self.active is not None or self.exporting or self.stopping:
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
        if stage == "preview":
            summary = read_json(path / "preview" / "summary.json")
            manifest["retention"] = {key: summary.get(key) for key in STATISTICS}
        if recovered:
            event["message"] = f"Verified an existing {stage} checkpoint after interruption; this stage was not rerun."
        manifest["events"].append(event)
        request = manifest["request"]
        reason = None
        if manifest["status"] == "cancelling":
            manifest.update(status="cancelled", stage=None)
        elif stage == "doublets":
            reason = "Doublet scoring complete. Build QC rules to review library scores, thresholds and unassessed cells."
        elif stage == "preview" and summary.get("empty_result"):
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
