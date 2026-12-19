"""Project catalogue and immutable version relationships for local datasets."""

import re
from pathlib import Path
from typing import Any

from sc_analyst.storage import read_json, write_json

STATISTICS = ("cells_before", "cells_retained", "genes_before", "genes_retained")


class Project:
    """Group version manifests without opening matrices or rewriting older projects."""

    def __init__(self, root: Path, identifier: str, versions: list[dict[str, Any]]) -> None:
        """Assign chronological numbers to legacy records until their next edit."""
        if not re.fullmatch("[a-f0-9]{32}", identifier):
            raise ValueError("Invalid project identifier.")
        self.id = identifier
        self.root = root
        self.path = root / f".project-{identifier}.json"
        if self.path.is_symlink() or self.path.is_junction():
            raise ValueError("Invalid project metadata path.")
        self.metadata = read_json(self.path) if self.path.exists() else {}
        for number, run in enumerate(reversed(versions), 1):
            run.setdefault("version", number)
        self.versions = sorted(versions, key=lambda run: run["version"], reverse=True)
        self.next_version = max(self.metadata.get("last_version", 0), self.versions[0]["version"]) + 1

    def update(self, **changes: Any) -> None:
        """Save mutable project information independently of scientific records."""
        self.metadata.update(changes)
        write_json(self.path, self.metadata)

    def summary(self) -> dict[str, Any]:
        """Describe one dataset and the latest version for the home page."""
        first, latest = self.versions[-1], self.versions[0]
        request = first["request"]
        inputs = request.get("inputs") or [request]
        source = Path(inputs[0]["input_path"].replace("\\", "/")).name
        if len(inputs) > 1:
            source += f" + {len(inputs) - 1} more"
        legacy_name = first.get("name") if not first.get("snapshot_format") else None
        return {"id": self.id, "name": self.metadata.get("name") or legacy_name or source, "latest_name": latest.get("name"),
                "source": source, "latest_id": latest["id"], "version_count": len(self.versions),
                "active": any(run["status"] in {"running", "pause_requested", "cancelling"} for run in self.versions),
                **{key: latest.get(key) for key in ("created_at", "status", "completed", "version", "retention")}}

    def history(self) -> list[dict[str, Any]]:
        """Return settings, lineage and outcomes without exposing source paths."""
        name = self.summary()["name"]
        history = []
        for run in self.versions:
            entry = {key: run.get(key) for key in ("id", "name", "parent_id", "created_at", "status", "version")}
            entry.update(project_name=name, operation=run.get("operation", "qc"), ready="plan" in run["completed"])
            entry["filters"] = {key: run["request"].get(key) for key in (
                "thresholds", "adaptive", "mad_scope", "mad_multiplier", "mad_transform", "sample_overrides", "doublets", "mt_prefix")}
            if "preview" in run["completed"]:
                stats = run.get("retention") or read_json(self.root / run["id"] / "preview" / "summary.json")
                entry.update({key: stats.get(key) for key in STATISTICS})
            history.append(entry)
        return history
