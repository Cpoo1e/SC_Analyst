"""Optional library-wise Scrublet scoring and auditable doublet calls."""

import warnings
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import DoubletSettings
from sc_analyst.reporting import distribution
from sc_analyst.storage import read_json


def score_doublets(data: ad.AnnData, settings: DoubletSettings, progress: Callable[[str], None] | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Score raw counts independently per capture group without changing the input."""
    import scanpy as sc
    from skimage.filters import threshold_minimum

    if settings.batch_key not in data.obs:
        raise ValueError("Doublet grouping column is absent from cell metadata: " + settings.batch_key)
    batches = data.obs[settings.batch_key].astype("string")
    if batches.isna().any() or batches.str.strip().eq("").any():
        raise ValueError("Every cell needs a nonblank capture/library group for doublet analysis.")
    cells = pd.DataFrame({"doublet_group": batches.astype(str), "doublet_score": np.nan}, index=data.obs_names)
    cells.index.name = "cell_id"
    groups: dict[str, Any] = {}
    for group in sorted(batches.unique()):
        if progress:
            progress(f"Capture/library {group}: starting Scrublet on a copy of input counts. Its internal filtering, normalisation and feature selection do not change the QC/export count matrix.")
        selected = batches.eq(group).to_numpy(dtype=bool)
        subset = data[selected].copy()
        entry: dict[str, Any] = {"input_cells": subset.n_obs, "scored_cells": 0, "auto_threshold": None, "warnings": []}
        groups[str(group)] = entry
        if subset.n_obs < 4 or subset.n_vars < 3:
            entry["warnings"].append("Too few cells or features for Scrublet; these cells remain unassessed.")
            continue
        components = min(30, subset.n_obs - 2, subset.n_vars - 2)
        entry["n_prin_comps"] = components
        try:
            with warnings.catch_warnings(record=True) as captured:
                warnings.simplefilter("always")
                # Final calls are resolved below; zero keeps the unused rate summary defined.
                sc.pp.scrublet(subset, expected_doublet_rate=settings.expected_rate, n_prin_comps=components,
                               threshold=0.0, random_state=0, use_approx_neighbors=False, verbose=False)
            entry["warnings"] = list(dict.fromkeys(str(item.message)[:500] for item in captured if not issubclass(item.category, (FutureWarning, DeprecationWarning))))
            scores = pd.to_numeric(subset.obs["doublet_score"], errors="coerce")
            valid = np.isfinite(scores) & scores.between(0, 1)
            simulated = np.asarray(subset.uns["scrublet"]["doublet_scores_sim"], dtype=float)
            simulated = simulated[np.isfinite(simulated)]
            observed = scores[valid].to_numpy(dtype=float)
            edges = np.linspace(0, 1, 51)
            entry.update(scored_cells=len(observed), observed=distribution(observed, edges), simulated=distribution(simulated, edges))
            cells.loc[scores.index[valid], "doublet_score"] = scores[valid]
            try:
                automatic = float(threshold_minimum(simulated))
                if not 0 < automatic < 1:
                    raise ValueError("Automatic threshold is outside the score range.")
                entry["auto_threshold"] = automatic
            except (ValueError, RuntimeError, IndexError):
                entry["auto_threshold_warning"] = "No automatic threshold could be resolved. Inspect the score distributions and supply a threshold, or keep score-only mode."
        except (ValueError, RuntimeError, IndexError, ZeroDivisionError, FloatingPointError) as error:
            entry["warnings"].append("Scrublet could not assess this group: " + str(error)[:500])
        if progress:
            progress(f"Capture/library {group}: scoring finished; {entry['scored_cells']:,} / {entry['input_cells']:,} cells have valid scores. Predictions require the separately resolved threshold.")
    return cells, {"method": "Scanpy Scrublet", "scanpy_version": version("scanpy"), "batch_key": settings.batch_key,
                   "expected_rate": settings.expected_rate, "random_state": 0, "scoring_call_threshold": 0.0, "groups": groups,
                   "basis": "Raw input counts, separately per supplied capture/library group. Scrublet internally filters features/cells; omitted cells remain unassessed. Calls use score > threshold; predicted doublets are not confirmed identities."}


def attach_doublets(run: Path, cells: pd.DataFrame, settings: DoubletSettings) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Align saved scores by cell ID and resolve calls for the current revision."""
    if settings.mode == "off":
        return cells.copy(deep=False), {"mode": "off", "groups": {}, "warnings": [], "requires_review": False}
    if not (run / "doublets" / "summary.json").exists():
        raise ValueError("Doublet scoring has not completed. Continue the run before using these scores.")
    summary = read_json(run / "doublets" / "summary.json")
    if summary["batch_key"] != settings.batch_key or summary["expected_rate"] != settings.expected_rate:
        raise ValueError("Saved doublet scores do not match the requested grouping or expected rate.")
    scores = pd.read_csv(run / "doublets" / "cells.tsv", sep="\t", index_col="cell_id", dtype={"cell_id": str, "doublet_group": str}, keep_default_na=False)
    if not scores.index.is_unique or not cells.index.is_unique or len(scores) != len(cells) or not scores.index.isin(cells.index).all():
        raise ValueError("Doublet cell IDs do not match the QC metrics.")
    result = cells.join(scores)
    if set(result["doublet_group"]) != set(summary["groups"]):
        raise ValueError("Saved doublet groups do not match their scoring summary.")
    result["doublet_score"] = pd.to_numeric(result["doublet_score"], errors="coerce")
    result["doublet_score"] = result["doublet_score"].where(result["doublet_score"].between(0, 1))
    result["doublet_threshold"] = np.nan
    result["doublet_status"] = "unassessed"
    result["predicted_doublet"] = False
    summary.update(mode=settings.mode, warnings=[], requires_review=False)
    for group, entry in summary["groups"].items():
        threshold = settings.threshold if settings.threshold is not None else entry["auto_threshold"]
        selected = result["doublet_group"].eq(group)
        scored = selected & np.isfinite(result["doublet_score"])
        called = scored if threshold is not None else pd.Series(False, index=result.index)
        result.loc[selected, "doublet_threshold"] = threshold if threshold is not None else np.nan
        result.loc[scored, "doublet_status"] = "no_threshold"
        result.loc[called, "doublet_status"] = "called"
        if threshold is not None:
            result.loc[called, "predicted_doublet"] = result.loc[called, "doublet_score"].gt(threshold)
        entry.update(threshold=threshold, threshold_source="User value" if settings.threshold is not None else "Automatic simulated-score minimum",
                     predicted_doublets=int(result.loc[selected, "predicted_doublet"].sum()), unassessed_cells=int((selected & ~called).sum()))
        summary["warnings"].extend(f"{group}: {message}" for message in entry["warnings"])
        if threshold is None and entry.get("auto_threshold_warning"):
            summary["warnings"].append(f"{group}: {entry['auto_threshold_warning']}")
        if entry["unassessed_cells"]:
            summary["warnings"].append(f"{group}: {entry['unassessed_cells']} cells have no doublet call and are not removed by this rule.")
    summary["requires_review"] = bool(summary["warnings"])
    return result, summary
