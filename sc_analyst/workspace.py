"""Exact full-population QC selections with bounded browser plot payloads."""

from functools import lru_cache
from pathlib import Path
from threading import Event
from typing import Any

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.contracts import RunRequest, WorkspaceRequest, validate_code
from sc_analyst.doublets import attach_doublets
from sc_analyst.qc import build_policy
from sc_analyst.reporting import distribution
from sc_analyst.storage import read_json

POINT_LIMIT = 12000
PALETTE = ["#559896", "#6c7b88", "#6078cb", "#bd8b31", "#985dae", "#2488a3", "#75843a", "#ad687f"]


def polygon_mask(x: np.ndarray, y: np.ndarray, polygon: list[tuple[float, float]]) -> np.ndarray:
    """Select polygon interiors and edges using every cell's original plot coordinates."""
    inside = np.zeros(len(x), dtype=bool)
    boundary = inside.copy()
    for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]):
        dx, dy = x1 - x0, y1 - y0
        cross = (x - x0) * dy - (y - y0) * dx
        tolerance = 1e-10 * max(1.0, abs(dx), abs(dy))
        boundary |= (np.abs(cross) <= tolerance) & (x >= min(x0, x1) - tolerance) & (x <= max(x0, x1) + tolerance) & (y >= min(y0, y1) - tolerance) & (y <= max(y0, y1) + tolerance)
        if dy != 0:
            inside ^= ((y0 > y) != (y1 > y)) & (x < dx * (y - y0) / dy + x0)
    return inside | boundary


@lru_cache(maxsize=1)
def workspace_metrics(run: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Cache one immutable metric snapshot so threshold gestures do not repeatedly parse TSVs."""
    cells = pd.read_csv(run / "metrics" / "cells.tsv", sep="\t", index_col="cell_id", dtype={"cell_id": str, "sample": str}, keep_default_na=False)
    imported = ad.read_h5ad(run / "import" / "counts.h5ad", backed="r")
    try:
        if not imported.obs_names.is_unique or not cells.index.is_unique or set(imported.obs_names) != set(cells.index):
            raise ValueError("QC cell IDs do not match the imported matrix.")
        for column in imported.obs:
            key = "annotation__" + column if column in {"cell_type", "celltype", "cell_type_annotation", "annotation"} else "metadata__" + column
            if column != "sample" and key not in cells:
                cells[key] = imported.obs.loc[cells.index, column].astype("string").fillna("Unlabelled").to_numpy()
    finally:
        imported.file.close()
    return cells, read_json(run / "metrics" / "summary.json")


def workspace_population(run: Path, request: WorkspaceRequest) -> dict[str, Any]:
    """Resolve a draft against immutable metrics and return exact selection masks."""
    manifest = read_json(run / "run.json")
    original = RunRequest.model_validate(manifest["request"])
    settings = request.settings or original
    for field in ("input_path", "metadata_path", "counts_layer", "mt_prefix"):
        if getattr(settings, field) != getattr(original, field):
            raise ValueError("Workspace drafts cannot change imported data or mitochondrial matching; create a revision first.")
    cells, metrics = workspace_metrics(run)
    code, policy = build_policy(settings, metrics, cells)
    plan = validate_code(code, list(metrics["samples"]), settings.thresholds, metrics["mt_genes"] > 0, settings.disabled, settings.sample_overrides)
    doublets_pending = settings.doublets.mode != "off" and ("doublets" not in manifest["completed"] or
                       (original.doublets.batch_key, original.doublets.expected_rate) != (settings.doublets.batch_key, settings.doublets.expected_rate))
    if not doublets_pending:
        cells, doublets = attach_doublets(run, cells, settings.doublets)
    else:
        doublets = {"mode": settings.doublets.mode, "groups": {}, "warnings": ["Doublet scores for these settings are pending. This draft shows cell-metric filters only; apply a revision to run scoring."], "requires_review": True}
    keep = np.ones(len(cells), dtype=bool)
    failures: dict[str, np.ndarray] = {}
    for parameter, metric, lower in (("min_genes", "n_genes", True), ("max_genes", "n_genes", False), ("min_counts", "total_counts", True), ("max_counts", "total_counts", False), ("max_pct_mt", "pct_mt", False)):
        failed = np.zeros(len(cells), dtype=bool)
        for sample, bounds in plan["samples"].items():
            value = bounds[parameter]
            if value is not None:
                values = cells[metric].to_numpy(dtype=float)
                failed |= cells["sample"].eq(sample).to_numpy() & (values < value if lower else values > value)
        failures[parameter] = failed
        keep &= ~failed
    if settings.doublets.mode == "remove" and not doublets_pending:
        failures["doublet"] = cells["predicted_doublet"].to_numpy(dtype=bool)
        keep &= ~failures["doublet"]
    scope = cells["sample"].eq(request.sample).to_numpy() if request.sample else np.ones(len(cells), dtype=bool)
    if not scope.any():
        raise ValueError("Select a sample present in this run.")
    x = cells[request.x].to_numpy(dtype=float)
    y = cells[request.y].to_numpy(dtype=float)
    if request.log_x:
        x = np.log10(x + 1)
    if request.log_y:
        y = np.log10(y + 1)
    selected = scope.copy()
    if request.rule is not None:
        if request.rule not in failures:
            raise ValueError("This exclusion rule is unavailable in the current draft.")
        selected &= failures[request.rule]
        if request.rule_only:
            for name, failed in failures.items():
                if name != request.rule:
                    selected &= ~failed
    if request.polygon:
        selected &= polygon_mask(x, y, request.polygon)
    if request.cell_id is not None:
        if request.cell_id not in cells.index or not scope[cells.index.get_loc(request.cell_id)]:
            raise ValueError("The selected cell is outside the current sample scope.")
        selected &= cells.index.to_numpy() == request.cell_id
    return {"cells": cells, "settings": settings, "metrics": metrics, "plan": plan, "policy": policy,
            "doublets": doublets, "doublets_pending": doublets_pending, "keep": keep, "failures": failures,
            "scope": scope, "selected": selected, "x": x, "y": y}


def raw_gene_values(run: Path, cells: pd.DataFrame, gene_id: str, scope: np.ndarray) -> np.ndarray:
    """Read one exact feature in sparse row blocks and align it by immutable cell IDs."""
    data = ad.read_h5ad(run / "import" / "counts.h5ad", backed="r")
    try:
        gene = data.var_names.get_indexer([gene_id])[0]
        positions = data.obs_names.get_indexer(cells.index)
        if gene < 0:
            raise ValueError("Choose an exact gene ID from the gene search results.")
        if (positions < 0).any() or not cells.index.is_unique or len(cells) != data.n_obs:
            raise ValueError("QC cell IDs do not match the imported matrix.")
        values = np.zeros(len(cells), dtype=float)
        target = np.flatnonzero(scope)
        target = target[np.argsort(positions[target])]
        source = positions[target]
        offset = 0
        while offset < len(source):
            start = int(source[offset] // 2048) * 2048
            end = int(np.searchsorted(source, start + 2048))
            column = data.X[start:start + 2048, [int(gene)]]
            block = np.asarray(column.toarray() if sparse.issparse(column) else column).ravel()
            values[target[offset:end]] = block[source[offset:end] - start]
            offset = end
        return values
    finally:
        data.file.close()


def workspace_view(run: Path, request: WorkspaceRequest) -> dict[str, Any]:
    """Return full-data summaries and either every visible point or aggregated tiles."""
    population = workspace_population(run, request)
    cells, scope, selected, keep = (population[key] for key in ("cells", "scope", "selected", "keep"))
    x, y = population["x"], population["y"]
    failure_count = np.zeros(len(cells), dtype=np.uint8)
    for failed in population["failures"].values():
        failure_count += failed
    count, total = int(selected.sum()), int(scope.sum())
    summary: dict[str, Any] = {"selected_cells": count, "scope_cells": total, "selected_percent": 100 * count / total,
        "selected_retained": int((selected & keep).sum()), "selected_excluded": int((selected & ~keep).sum()),
        "scope_retained": int((scope & keep).sum()), "medians": {name: float(cells.loc[selected, name].median()) if count else None for name in ("total_counts", "n_genes", "pct_mt")},
        "rules": [{"rule": name, "cells": int((selected & failed).sum()), "scope_cells": int((scope & failed).sum()),
                   "unique_cells": int((scope & failed & (failure_count == 1)).sum())} for name, failed in population["failures"].items()],
        "samples": [{"sample": str(name), "cells": int(size)} for name, size in cells.loc[selected].groupby("sample").size().items()], "annotations": [], "annotation_groups_truncated": []}
    annotations = [name for name in cells if name.startswith(("annotation__", "metadata__"))]
    for name in annotations:
        groups = cells.loc[selected].groupby(name).size().sort_values(ascending=False, kind="stable")
        summary["annotations"].extend({"column": name.split("__", 1)[1], "label": str(label), "cells": int(size)} for label, size in groups.head(30).items())
        if len(groups) > 30:
            summary["annotations"].append({"column": name.split("__", 1)[1], "label": f"Other labels ({len(groups) - 30} categories)", "cells": int(groups.iloc[30:].sum())})
            summary["annotation_groups_truncated"].append(name.split("__", 1)[1])
    if "doublet_score" in cells:
        scores = cells.loc[selected, "doublet_score"].dropna()
        summary["doublets"] = {"scored_cells": len(scores), "median_score": float(scores.median()) if len(scores) else None,
                              "predicted_cells": int(cells.loc[selected, "predicted_doublet"].sum()),
                              "unassessed_cells": int(cells.loc[selected, "doublet_status"].ne("called").sum())}
    bounds = [0.0, max(1.0, float(x[scope].max())) * 1.03, 0.0, max(1.0, float(y[scope].max())) * 1.03]
    view = list(request.viewport) if request.viewport else bounds
    visible = scope & (x >= view[0]) & (x <= view[1]) & (y >= view[2]) & (y <= view[3])
    category = None
    continuous = None
    legend: list[dict[str, str]] = []
    if request.color == "retention":
        category = np.where(keep, "Retained", "Excluded")
        labels = ["Retained", "Excluded"]
    elif request.color == "sample" or request.color in annotations:
        category = cells["sample" if request.color == "sample" else request.color].astype(str).to_numpy()
        labels = sorted(set(category[scope]))
    elif request.color == "doublet_score":
        if "doublet_score" not in cells:
            raise ValueError("Run doublet scoring before colouring by its scores.")
        continuous = cells["doublet_score"].to_numpy(dtype=float)
    elif request.color == "gene":
        if not request.gene_id:
            raise ValueError("Choose a gene before colouring by expression.")
        continuous = raw_gene_values(run, cells, request.gene_id, scope)
    else:
        raise ValueError("Choose an available plot colour.")
    if category is not None:
        category_codes = pd.Categorical(category, categories=labels).codes.astype(np.int64)
        legend = [{"label": label, "color": PALETTE[index % len(PALETTE)]} for index, label in enumerate(labels[:32])]
    legend_note = f"Showing 32 of {len(labels)} category labels; hover a point/tile for its label. " if category is not None and len(labels) > 32 else ""
    if category is not None and len(labels) > len(PALETTE):
        legend_note += "Category colours repeat; labels identify groups exactly."
    finite = continuous[scope & np.isfinite(continuous)] if continuous is not None else np.array([])
    color_range = [0, 1] if request.color == "doublet_score" else [0, max(1.0, float(finite.max())) if len(finite) else 1]
    density = request.display == "density" or (request.display == "auto" and visible.sum() > POINT_LIMIT)
    points, tiles = [], []
    if density:
        nx, ny = 64, 48
        xedges, yedges = np.linspace(view[0], view[1], nx + 1), np.linspace(view[2], view[3], ny + 1)
        ix = np.clip(np.searchsorted(xedges, x[visible], side="right") - 1, 0, nx - 1)
        iy = np.clip(np.searchsorted(yedges, y[visible], side="right") - 1, 0, ny - 1)
        bins = ix * ny + iy
        counts = np.bincount(bins, minlength=nx * ny)
        selected_counts = np.bincount(bins, weights=selected[visible], minlength=nx * ny)
        retained_counts = np.bincount(bins, weights=keep[visible], minlength=nx * ny)
        if continuous is not None:
            values = continuous[visible]
            valid = np.isfinite(values)
            totals = np.bincount(bins[valid], weights=values[valid], minlength=nx * ny)
            denominators = np.bincount(bins[valid], minlength=nx * ny)
            averages = np.divide(totals, denominators, out=np.full(nx * ny, np.nan), where=denominators > 0)
        else:
            codes = category_codes[visible]
            pairs, frequencies = np.unique(codes * (nx * ny) + bins, return_counts=True)
            dominant = np.zeros(nx * ny, dtype=np.int64)
            dominant_counts = np.zeros(nx * ny, dtype=np.int64)
            for pair, frequency in zip(pairs, frequencies):
                code, bin_id = divmod(int(pair), nx * ny)
                if frequency > dominant_counts[bin_id]:
                    dominant[bin_id], dominant_counts[bin_id] = code, frequency
        for bin_id in np.flatnonzero(counts):
            i, j = divmod(int(bin_id), ny)
            value = float(averages[bin_id]) if continuous is not None and np.isfinite(averages[bin_id]) else None
            label = labels[dominant[bin_id]] if category is not None else None
            tiles.append({"x0": float(xedges[i]), "x1": float(xedges[i + 1]), "y0": float(yedges[j]), "y1": float(yedges[j + 1]),
                          "cells": int(counts[bin_id]), "selected": int(selected_counts[bin_id]), "retained": int(retained_counts[bin_id]),
                          "category": label, "color": PALETTE[int(dominant[bin_id]) % len(PALETTE)] if category is not None else None, "value": value,
                          "dominant_cells": int(dominant_counts[bin_id]) if category is not None else None})
        sampled = False
    else:
        positions = np.flatnonzero(visible)
        sampled = len(positions) > POINT_LIMIT
        if sampled:
            positions = np.sort(np.random.default_rng(0).choice(positions, POINT_LIMIT, replace=False))
        for index in positions:
            label = str(category[index]) if category is not None else None
            value = float(continuous[index]) if continuous is not None and np.isfinite(continuous[index]) else None
            points.append({"id": str(cells.index[index]), "x": float(x[index]), "y": float(y[index]), "category": label,
                           "color": PALETTE[int(category_codes[index]) % len(PALETTE)] if category is not None else None, "value": value, "selected": bool(selected[index]), "retained": bool(keep[index]),
                           "counts": float(cells.iloc[index]["total_counts"]), "genes": int(cells.iloc[index]["n_genes"]), "mt": float(cells.iloc[index]["pct_mt"])})
    metrics = {}
    for metric in ("total_counts", "n_genes", "pct_mt"):
        values = cells[metric].to_numpy(dtype=float)
        before = distribution(values[scope])
        edges = np.asarray(before["histogram"]["edges"])
        metrics[metric] = {"before": before, "after": distribution(values[scope & keep], edges), "selected": distribution(values[selected], edges)}
    return {"summary": summary, "points": points, "tiles": tiles, "density": bool(density), "sampled": bool(sampled), "metrics": metrics,
            "visible_cells": int(visible.sum()), "drawn_points": len(points), "bounds": bounds, "view": view,
            "legend": legend, "legend_note": legend_note, "color_range": color_range, "annotations": annotations, "samples": list(population["plan"]["samples"]),
            "thresholds": population["plan"]["samples"], "doublets": population["doublets"], "doublets_pending": population["doublets_pending"],
            "warnings": population["policy"]["warnings"], "mt_available": bool(population["metrics"]["mt_genes"]),
            "selection_active": bool(request.polygon or request.cell_id is not None or request.rule is not None),
            "basis": "Original input QC metrics. Threshold drafts affect cell retention only; gene prevalence is evaluated when the revision runs. Selections and summaries include every matching cell, independent of display sampling, density bins or zoom."}


def selection_genes(run: Path, request: WorkspaceRequest, cancelled: Event) -> dict[str, Any]:
    """Compare exact gene detection with the unselected cells within each shared sample."""
    if cancelled.is_set():
        raise ValueError("Gene comparison cancelled.")
    population = workspace_population(run, request)
    cells, scope, selected = (population[key] for key in ("cells", "scope", "selected"))
    if not request.polygon and request.cell_id is None and request.rule is None:
        raise ValueError("Select a cell or draw a region before comparing gene detection.")
    comparisons = []
    comparable = np.zeros(len(cells), dtype=bool)
    weights = np.zeros(len(cells), dtype=float)
    for sample, frame in cells.loc[scope].groupby("sample", sort=True):
        rows = cells.index.get_indexer(frame.index)
        selected_rows, reference_rows = rows[selected[rows]], rows[~selected[rows]]
        n_selected, n_reference = len(selected_rows), len(reference_rows)
        if n_selected and n_reference:
            comparable[rows] = True
            weights[selected_rows], weights[reference_rows] = 1.0, -n_selected / n_reference
            comparisons.append({"sample": str(sample), "selected_cells": n_selected, "reference_cells": n_reference})
    if not comparisons:
        raise ValueError("A comparison needs selected and unselected cells within at least one shared sample.")
    data = ad.read_h5ad(run / "import" / "counts.h5ad", backed="r")
    try:
        positions = cells.index.get_indexer(data.obs_names)
        if (positions < 0).any() or not cells.index.is_unique or len(cells) != data.n_obs:
            raise ValueError("QC cell IDs do not match the imported matrix.")
        effect = np.zeros(data.n_vars)
        selected_detection = np.zeros(data.n_vars, dtype=np.int64)
        reference_detection = np.zeros(data.n_vars, dtype=np.int64)
        selected_total = sum(entry["selected_cells"] for entry in comparisons)
        reference_total = sum(entry["reference_cells"] for entry in comparisons)
        weights /= selected_total
        for start in range(0, data.n_obs, 2048):
            if cancelled.is_set():
                raise ValueError("Gene comparison cancelled.")
            indexes = positions[start:start + 2048]
            group_rows = comparable[indexes]
            if not group_rows.any():
                continue
            detected = sparse.csr_matrix(data.X[start:start + 2048]) > 0
            selected_detection += np.asarray(detected[group_rows & selected[indexes]].sum(axis=0)).ravel().astype(np.int64)
            reference_detection += np.asarray(detected[group_rows & ~selected[indexes]].sum(axis=0)).ravel().astype(np.int64)
            effect += np.asarray(detected.T @ weights[indexes]).ravel()
        details = [{**entry, "weight": entry["selected_cells"] / selected_total} for entry in comparisons]
        ranked = np.lexsort((np.arange(data.n_vars), -selected_detection, -effect))
        ranked = [int(index) for index in ranked if effect[index] > 1e-12 and selected_detection[index] > 0][:25]
        symbols = data.var.get("gene_symbols", pd.Series(data.var_names, index=data.var_names)).astype(str)
        genes = [{"gene_id": str(data.var_names[index]), "symbol": str(symbols.iloc[index]),
                  "selected_detected": int(selected_detection[index]), "selected_cells": selected_total,
                  "reference_detected": int(reference_detection[index]), "reference_cells": reference_total,
                  "selected_percent": 100 * int(selected_detection[index]) / selected_total,
                  "reference_percent": 100 * int(reference_detection[index]) / reference_total,
                  "within_sample_difference_pp": 100 * float(effect[index])} for index in ranked]
        return {"genes": genes, "comparisons": details, "selection_cells": int(selected.sum()),
                "compared_selected_cells": selected_total, "compared_reference_cells": reference_total,
                "basis": "Exploratory raw-count detection (>0), not differential-expression testing or inferred cell identities. Ranking uses selected-cell-weighted within-sample detection differences. Pooled percentages are descriptive and may differ from the weighted difference. Samples lacking either selected or reference cells are omitted. Every matching cell in comparable samples contributes; no plot subsampling is used."}
    finally:
        data.file.close()


def sample_comparison(run: Path, group_by: str, sample: str) -> dict[str, Any]:
    """Summarise saved retention and input QC metrics across supplied metadata groups."""
    manifest = read_json(run / "run.json")
    cells, _ = workspace_metrics(run)
    columns = [name for name in cells if name.startswith(("metadata__", "annotation__"))]
    if group_by and group_by not in columns:
        raise ValueError("Choose a supplied metadata column for comparison.")
    frame = cells.copy()
    filtered = "preview" in manifest["completed"]
    if filtered:
        saved = pd.read_csv(run / "preview" / "cells.tsv", sep="\t", index_col="cell_id", dtype={"cell_id": str}, keep_default_na=False)
        if not saved.index.is_unique or set(saved.index) != set(frame.index):
            raise ValueError("Preview cell IDs do not match input metrics.")
        frame["retained"] = saved.loc[frame.index, "retained"].astype(str).eq("True").to_numpy()
    if sample:
        frame = frame[frame["sample"].eq(sample)]
        if frame.empty:
            raise ValueError("Choose a sample present in the saved report.")
    keys = ["sample", group_by] if group_by else ["sample"]
    groups = frame.groupby(keys, sort=True, dropna=False)
    rows = []
    total_groups = groups.ngroups
    for key, group in groups:
        values = key if isinstance(key, tuple) else (key,)
        retained = int(group["retained"].sum()) if filtered else None
        rows.append({"sample": str(values[0]), "label": str(values[1]) if group_by else None,
                     "input": len(group), "retained": retained, "removed": len(group) - retained if filtered else None,
                     "median_counts": float(group["total_counts"].median()), "median_genes": float(group["n_genes"].median()), "median_mt": float(group["pct_mt"].median())})
        if len(rows) == 200:
            break
    return {"columns": columns, "rows": rows, "total_groups": total_groups, "filtered": filtered,
            "basis": "Saved checkpoint retention and original input QC metric medians, before gene filtering. All cells contribute to each group. Up to 200 groups are displayed; full records are available in the downloaded tables."}
