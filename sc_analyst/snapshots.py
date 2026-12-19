"""Compact QC snapshots aligned to immutable input cell and feature order."""

from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path

import numpy as np
import pandas as pd

from sc_analyst.reporting import METRICS
from sc_analyst.storage import read_json, sha256


def save_selection(work: Path, cells: pd.DataFrame, genes: pd.DataFrame) -> None:
    """Keep bit masks and only the columns that differ from shared input measurements."""
    keep_cells = cells["retained"].to_numpy(dtype=bool)
    keep_genes = genes["retained"].to_numpy(dtype=bool)
    np.savez_compressed(work / "selection.npz", cells=np.packbits(keep_cells), genes=np.packbits(keep_genes))
    columns = [key for key in cells if key.startswith("doublet_") or key in {"predicted_doublet", "exclusion_reason"}]
    if not keep_genes.all():
        columns.extend("final_" + key for key in METRICS)
    cells.to_csv(work / "cells.delta.tsv.gz", columns=columns, sep="\t", index=False)
    if not keep_cells.all():
        genes.to_csv(work / "genes.delta.tsv.gz", columns=["n_cells_after_cell_filter", "total_counts_after_cell_filter"],
                     sep="\t", index=False)


def selection(run: Path, kind: str) -> np.ndarray:
    """Read a verified mask with the exact saved length, excluding padding bits."""
    preview = run / "preview"
    path = preview / "selection.npz"
    checkpoint = read_json(preview / "checkpoint.json")
    if path.is_symlink() or not path.is_file() or sha256(path) != checkpoint["files"].get(path.name):
        raise ValueError("The saved QC selection failed its integrity check.")
    summary = read_json(preview / "summary.json")
    size = summary[kind + "_before"]
    with np.load(path, allow_pickle=False) as archive:
        packed = archive[kind]
    if packed.dtype != np.uint8 or packed.shape != ((size + 7) // 8,):
        raise ValueError("The saved QC selection has an invalid size.")
    mask = np.unpackbits(packed, count=size).view(bool)
    if mask.sum() != summary[kind + "_retained"]:
        raise ValueError("The saved QC selection disagrees with its retention summary.")
    return mask


def table_chunks(path: Path) -> Iterator[pd.DataFrame]:
    """Read legacy tables or join aligned preview columns in bounded row blocks."""
    options = dict(sep="\t", dtype=str, keep_default_na=False, chunksize=10000)
    if path.parent.name != "preview" or path.is_file():
        with pd.read_csv(path, **options) as reader:
            yield from reader
        return
    run, kind = path.parent.parent, path.stem
    mask = selection(run, kind)
    delta = path.with_suffix(".delta.tsv.gz")
    expected = read_json(path.parent / "checkpoint.json")["files"].get(delta.name)
    if delta.is_symlink() or (expected is not None and (not delta.is_file() or sha256(delta) != expected)):
        raise ValueError("The saved QC columns failed their integrity check.")
    with ExitStack() as stack:
        base = stack.enter_context(pd.read_csv(run / "metrics" / path.name, **options))
        changes = stack.enter_context(pd.read_csv(delta, **options)) if expected is not None else None
        offset = 0
        for frame in base:
            keep = mask[offset:offset + len(frame)]
            offset += len(frame)
            if changes is not None:
                extra = next(changes, None)
                if extra is None or not extra.index.equals(frame.index):
                    raise ValueError("QC columns do not match the shared table.")
                frame = pd.concat([frame, extra], axis=1)
            frame["retained"] = np.where(keep, "True", "False")
            if kind == "cells":
                for key in METRICS:
                    if "final_" + key not in frame:
                        frame["final_" + key] = frame[key].where(keep, "")
            else:
                if changes is None:
                    for key in ("n_cells", "total_counts"):
                        frame[key + "_after_cell_filter"] = frame[key]
                frame["exclusion_reason"] = np.where(keep, "", "min_cells_per_gene")
            yield frame
        if offset != len(mask) or (changes is not None and next(changes, None) is not None):
            raise ValueError("QC table length does not match the shared dataset.")
