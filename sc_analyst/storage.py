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
from sc_analyst.science import sha256

STAGES = ("import", "metrics", "doublets", "plan", "preview", "export")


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
    write_json(directory / "checkpoint.json", {"stage": stage, "created_at": now(), "environment": env, "files": files})


def verify_checkpoint(directory: Path) -> None:
    """Verify artifact hashes and analysis versions; FastAPI is provenance only."""
    checkpoint = read_json(directory / "checkpoint.json")
    current = environment()
    mismatches = [
        f"{name}: {value} -> {current.get(name, 'not installed')}"
        for name, value in checkpoint["environment"].items()
        if name != "fastapi" and current.get(name) != value
    ]
    if mismatches:
        raise ValueError("Checkpoint package versions differ from this environment: " + "; ".join(mismatches) + ". Use the original image or start a new run.")
    for name, expected in checkpoint["files"].items():
        path = directory / name
        if path.parent != directory or not path.is_file() or sha256(path) != expected:
            raise ValueError(f"Checkpoint verification failed: {name}.")
