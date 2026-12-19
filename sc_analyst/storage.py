"""Durable JSON manifests and checkpoint verification."""

import csv
import json
import os
import platform
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd

from sc_analyst import __version__
from sc_analyst.contracts import QC_ENGINE_VERSION, TEMPLATE_VERSION
from sc_analyst.science import sha256

STAGES = ("import", "metrics", "doublets", "plan", "preview", "export")
CHECKPOINT_COMPATIBILITY = {"format": 1, "engine": QC_ENGINE_VERSION, "template": TEMPLATE_VERSION}


def now() -> str:
    """Return a portable UTC timestamp for provenance."""
    return datetime.now(timezone.utc).isoformat()


def read_cells(path: Path) -> pd.DataFrame:
    """Preserve identifiers and supplied labels verbatim while inferring numeric metrics."""
    with path.open(encoding="utf-8", newline="") as handle:
        columns = next(csv.reader(handle, delimiter="\t"))
    labels = {name: str for name in columns if name in {"cell_id", "sample", "doublet_group"} or name.startswith(("annotation__", "metadata__"))}
    return pd.read_csv(path, sep="\t", index_col="cell_id", dtype=labels, keep_default_na=False)


def read_genes(path: Path) -> pd.DataFrame:
    """Read saved feature metrics with literal gene IDs and symbols."""
    return pd.read_csv(path, sep="\t", index_col="gene_id", dtype={"gene_id": str, "gene_symbols": str}, keep_default_na=False)


def read_json(path: Path) -> dict[str, Any]:
    """Read a manifest or stage summary."""
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: dict[str, Any]) -> None:
    """Atomically replace a JSON document after flushing its contents."""
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def environment() -> dict[str, str]:
    """Capture actual scientific package versions for each run."""
    result = {"sc_analyst": __version__, "python": platform.python_version(), **{name: version(name) for name in ("anndata", "numpy", "pandas", "scipy", "h5py", "fastapi")}}
    for name in ("scanpy", "scikit-learn", "scikit-image"):
        try:
            result[name] = version(name)
        except PackageNotFoundError:
            pass
    return result


def seal_checkpoint(directory: Path, stage: str, env: dict[str, str]) -> None:
    """Write hashes only after every stage artifact has been produced."""
    files = {file.name: sha256(file) for file in directory.iterdir() if file.is_file()}
    source = Path(__file__).parent
    modules = ("contracts", "doublets", "qc", "reporting", "science", "snapshots", "worker")
    implementation = {name: sha256(source / (name + ".py")) for name in modules}
    write_json(directory / "checkpoint.json", {"stage": stage, "created_at": now(), "environment": env,
                                               "compatibility": CHECKPOINT_COMPATIBILITY,
                                               "source_sha256": implementation, "files": files})


def verify_checkpoint(directory: Path) -> None:
    """Check the saved format, scientific versions and artifact hashes before reuse."""
    marker = directory / "checkpoint.json"
    if directory.is_symlink() or directory.is_junction() or marker.is_symlink() or not marker.is_file():
        raise ValueError("Checkpoint verification failed: missing or redirected checkpoint.")
    checkpoint = read_json(marker)
    files = checkpoint.get("files")
    if not isinstance(files, dict) or not files or not checkpoint.get("environment"):
        raise ValueError("Checkpoint verification failed: incomplete manifest.")
    if directory.name in STAGES:
        if checkpoint.get("stage") != directory.name:
            raise ValueError("Checkpoint verification failed: incorrect stage.")
        if any(entry.name != marker.name and entry.name not in files for entry in directory.iterdir()):
            raise ValueError("Checkpoint verification failed: unrecorded artifacts.")
    current = environment()
    recorded = checkpoint["environment"]
    ignored = {"fastapi"}
    if "compatibility" in checkpoint:
        if checkpoint["compatibility"] != CHECKPOINT_COMPATIBILITY:
            raise ValueError("Checkpoint format or QC rules differ. Use the original application or start a new run.")
        ignored.add("sc_analyst")
    elif recorded.get("sc_analyst") == "0.2.0-beta.1" and current.get("sc_analyst") in {"0.2.0-beta.2", "0.2.0-beta.3"}:
        # Beta 1 stored its engine and template on the run, before versioned checkpoints.
        manifest = read_json(directory.parent / "run.json")
        if manifest.get("qc_engine_version") == QC_ENGINE_VERSION and manifest.get("template_version") == TEMPLATE_VERSION:
            ignored.add("sc_analyst")
    mismatches = [
        f"{name}: {value} -> {current.get(name, 'not installed')}"
        for name, value in recorded.items()
        if name not in ignored and current.get(name) != value
    ]
    if mismatches:
        raise ValueError("Checkpoint package versions differ from this environment: " + "; ".join(mismatches) + ". Use the original image or start a new run.")
    for name, expected in files.items():
        path = directory / name
        if Path(name).name != name or path.is_symlink() or not path.is_file() or sha256(path) != expected:
            raise ValueError(f"Checkpoint verification failed: {name}.")
