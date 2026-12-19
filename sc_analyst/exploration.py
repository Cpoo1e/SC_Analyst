"""Read-only gene search and expression summaries for interactive QC views."""

from pathlib import Path
from typing import Any

import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse

from sc_analyst.reporting import distribution
from sc_analyst.snapshots import selection
from sc_analyst.storage import read_genes


def find_genes(run: Path, query: str, limit: int) -> list[dict[str, Any]]:
    """Find literal gene IDs or symbols without combining ambiguous symbol matches."""
    genes = read_genes(run / "metrics" / "genes.tsv")
    if query.strip():
        query = query.strip()
        genes = genes[genes.index.str.contains(query, case=False, regex=False) | genes["gene_symbols"].str.contains(query, case=False, regex=False)]
    genes = genes.nlargest(limit, "total_counts")
    return [{"id": str(identifier), "symbol": str(row["gene_symbols"]), "input_counts": float(row["total_counts"]), "input_detected_cells": int(row["n_cells"])} for identifier, row in genes.iterrows()]


def read_gene_values(run: Path, cells: pd.DataFrame, gene_id: str, scope: np.ndarray) -> tuple[np.ndarray, str]:
    """Read one feature in bounded row blocks, aligned to the supplied cell IDs."""
    data = ad.read_h5ad(run / "import" / "counts.h5ad", backed="r")
    try:
        gene_index = data.var_names.get_indexer([gene_id])[0]
        if gene_index < 0:
            raise ValueError("Select an exact gene ID from the search results.")
        positions = data.obs_names.get_indexer(cells.index)
        if (positions < 0).any() or not cells.index.is_unique or len(cells) != data.n_obs:
            raise ValueError("Cell IDs in this checkpoint do not match the imported counts.")
        values = np.zeros(len(cells), dtype=float)
        matrix = data.X
        target_rows = np.flatnonzero(scope)
        order = np.argsort(positions[target_rows])
        target_rows = target_rows[order]
        source_rows = positions[target_rows]
        offset, block_size = 0, 2048
        while offset < len(source_rows):
            start = int(source_rows[offset] // block_size) * block_size
            end = int(np.searchsorted(source_rows, start + block_size))
            column = matrix[start:start + block_size, [int(gene_index)]]
            block = np.asarray(column.toarray() if sparse.issparse(column) else column, dtype=float).reshape(-1)
            values[target_rows[offset:end]] = block[source_rows[offset:end] - start]
            offset = end
        return values, str(data.var.iloc[gene_index].get("gene_symbols", gene_id))
    finally:
        data.file.close()


def gene_profile(run: Path, sample: str, gene_id: str, stage: str, state: str) -> dict[str, Any]:
    """Summarize one raw-count column across all selected cells without changing checkpoints."""
    if state not in {"all", "retained", "removed"}:
        raise ValueError("Choose all, retained or removed cells.")
    if state != "all" and stage != "preview":
        raise ValueError("Cell retention is available after the filtering preview.")
    columns = ["cell_id", "sample", "total_counts", "n_genes"]
    compact = stage == "preview" and (run / stage / "selection.npz").exists()
    if state != "all" and not compact:
        columns.append("retained")
    source = "metrics" if compact else stage
    cells = pd.read_csv(run / source / "cells.tsv", usecols=columns, sep="\t", index_col="cell_id", dtype={"cell_id": str, "sample": str}, keep_default_na=False)
    selected_sample = cells["sample"].eq(sample).to_numpy() if sample else np.ones(len(cells), dtype=bool)
    if not selected_sample.any():
        raise ValueError("Select a sample present in this QC checkpoint.")
    values, symbol = read_gene_values(run, cells, gene_id, selected_sample)
    selected = selected_sample.copy()
    if state != "all":
        retained = selection(run, "cells") if compact else cells["retained"].astype(str).eq("True").to_numpy()
        selected &= retained if state == "retained" else ~retained
    x = np.log10(cells["total_counts"].to_numpy(dtype=float) + 1)
    y = np.log10(cells["n_genes"].to_numpy(dtype=float) + 1)
    xedges = np.linspace(0, max(float(x[selected_sample].max()), 1.0), 33)
    yedges = np.linspace(0, max(float(y[selected_sample].max()), 1.0), 33)
    counts, _, _ = np.histogram2d(x[selected], y[selected], bins=(xedges, yedges))
    totals, _, _ = np.histogram2d(x[selected], y[selected], bins=(xedges, yedges), weights=values[selected])
    detected, _, _ = np.histogram2d(x[selected], y[selected], bins=(xedges, yedges), weights=(values[selected] > 0).astype(float))
    mean_counts = np.divide(totals, counts, out=np.zeros_like(totals), where=counts > 0)
    fraction = np.divide(100 * detected, counts, out=np.zeros_like(detected), where=counts > 0)
    log_counts = np.log1p(values)
    edges = np.histogram_bin_edges(log_counts[selected_sample], bins=48)
    exported = None
    if compact:
        genes = read_genes(run / "metrics" / "genes.tsv")
        exported = bool(selection(run, "genes")[genes.index.get_loc(gene_id)])
    elif stage == "preview":
        genes = pd.read_csv(run / "preview" / "genes.tsv", usecols=["gene_id", "retained"], sep="\t", index_col="gene_id", dtype={"gene_id": str}, keep_default_na=False)
        exported = str(genes.loc[gene_id, "retained"]) == "True"
    population = values[selected]
    return {"gene": {"id": gene_id, "symbol": symbol, "retained_in_export": exported}, "sample": sample, "state": state, "stage": stage, "summary": {"sample_input_cells": int(selected_sample.sum()), "view_cells": int(selected.sum()), "detected_cells": int(np.count_nonzero(population)), "total_raw_counts": float(population.sum()), "mean_raw_counts": float(population.mean()) if len(population) else None}, "density": {"counts": counts.astype(int).tolist(), "mean_counts": mean_counts.tolist(), "detection_percent": fraction.tolist(), "xedges": xedges.tolist(), "yedges": yedges.tolist()}, "distribution": {"before": distribution(log_counts[selected_sample], edges), "after": distribution(log_counts[selected], edges) if state != "all" else None}, "basis": "Original imported raw counts and input QC coordinates. Every selected cell contributes, including zero expression. This is a binned QC view, not a cell-type embedding. Gene exclusion does not erase the input counts shown here."}
