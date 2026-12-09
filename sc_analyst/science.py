"""Count-matrix import and QC computations used by curated templates."""

import csv
import gzip
import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anndata as ad
import h5py
import numpy as np
import pandas as pd
from scipy import io, sparse

from sc_analyst.reporting import gene_groups
from sc_analyst.contracts import SampleInput


def sha256(path: Path) -> str:
    """Hash an input or checkpoint without reading it all into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def table_file(directory: Path, stem: str) -> Path:
    """Find an uncompressed or gzipped 10x matrix companion file."""
    for suffix in (".tsv.gz", ".tsv"):
        candidate = directory / (stem + suffix)
        if candidate.is_file():
            return candidate
    raise ValueError(f"Missing {stem}.tsv or {stem}.tsv.gz in the 10x folder.")


def validate_count_values(values: np.ndarray) -> None:
    """Reject invalid stored counts before conversion or sparse duplicate summation."""
    if not np.isfinite(values).all() or (values < 0).any() or not np.equal(values, np.floor(values)).all():
        raise ValueError("QC requires finite, non-negative integer raw counts. Select a counts layer for normalised .h5ad files.")
    if (values > 2**53 - 1).any():
        raise ValueError("Counts exceed exact integer representation in the supported numeric format.")


def read_counts(path: Path, layer: str | None) -> ad.AnnData:
    """Read cells-by-genes counts from supported local matrix formats."""
    if path.is_dir():
        matrix_path = next((path / name for name in ("matrix.mtx.gz", "matrix.mtx") if (path / name).is_file()), None)
        if matrix_path is None:
            raise ValueError("Select a 10x folder containing matrix.mtx or matrix.mtx.gz.")
        features_path = table_file(path, "features" if any(path.glob("features.tsv*")) else "genes")
        features = pd.read_csv(features_path, sep="\t", header=None, dtype=str, keep_default_na=False)
        barcodes = pd.read_csv(table_file(path, "barcodes"), sep="\t", header=None, dtype=str, keep_default_na=False)
        opener = gzip.open if matrix_path.suffix == ".gz" else open
        with opener(matrix_path, "rb") as handle:
            original = io.mmread(handle).T
            validate_count_values(original.data if sparse.issparse(original) else np.asarray(original))
            matrix = sparse.csr_matrix(original, dtype=np.float64)
        var = pd.DataFrame(index=pd.Index(features[0], name="gene_id"))
        var["gene_symbols"] = features[1].to_numpy() if 1 in features else features[0].to_numpy()
        data = ad.AnnData(matrix, obs=pd.DataFrame(index=pd.Index(barcodes[0], name="cell_id")), var=var)
        if 2 in features:
            data = data[:, (features[2] == "Gene Expression").to_numpy()].copy()
    elif path.suffix.lower() == ".h5ad":
        data = ad.read_h5ad(path)
        if layer:
            if layer not in data.layers:
                raise ValueError(f"The requested counts layer {layer!r} does not exist.")
            data.X = data.layers[layer].copy()
    elif path.suffix.lower() in (".h5", ".hdf5"):
        with h5py.File(path, "r") as handle:
            if "matrix" not in handle:
                raise ValueError("Only modern 10x HDF5 matrices are supported; use MTX for legacy 10x files.")
            group = handle["matrix"]
            matrix = sparse.csc_matrix((group["data"][:], group["indices"][:], group["indptr"][:]), shape=tuple(group["shape"][:]))
            validate_count_values(matrix.data)
            matrix = matrix.astype(np.float64)
            features = group["features"]
            var = pd.DataFrame({"gene_symbols": features["name"].asstr()[:]}, index=pd.Index(features["id"].asstr()[:], name="gene_id"))
            obs = pd.DataFrame(index=pd.Index(group["barcodes"].asstr()[:], name="cell_id"))
            data = ad.AnnData(matrix.T.tocsr(), obs=obs, var=var)
            if "feature_type" in features:
                data = data[:, features["feature_type"].asstr()[:] == "Gene Expression"].copy()
    elif path.suffix.lower() in (".csv", ".tsv"):
        separator = "\t" if path.suffix.lower() == ".tsv" else ","
        with path.open(encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(handle, delimiter=separator), [])
        if len(header) < 2 or len(set(header[1:])) != len(header[1:]) or any(not name.strip() for name in header[1:]):
            raise ValueError("CSV/TSV needs a cell-ID column and unique, non-empty gene columns.")
        frame = pd.read_csv(path, sep=separator, index_col=False, converters={0: str}, keep_default_na=False)
        frame = frame.set_index(frame.columns[0])
        data = ad.AnnData(sparse.csr_matrix(frame.to_numpy(dtype=np.float64)), obs=pd.DataFrame(index=frame.index.astype(str)), var=pd.DataFrame(index=frame.columns.astype(str)))
    else:
        raise ValueError("Use a 10x MTX folder, 10x .h5, .h5ad, or cells-by-genes CSV/TSV.")
    if layer and path.suffix.lower() != ".h5ad":
        raise ValueError("Counts-layer selection applies only to .h5ad input.")
    return data


def prepare_counts(path: Path, metadata: Path | None, layer: str | None) -> ad.AnnData:
    """Validate raw counts and attach explicit sample metadata."""
    data = read_counts(path, layer)
    if not data.n_obs or not data.n_vars:
        raise ValueError("The matrix must contain cells and gene-expression features.")
    if not data.obs_names.is_unique or not data.var_names.is_unique:
        raise ValueError("Cell and feature identifiers must be unique; duplicate gene symbols may use unique gene IDs.")
    if any(not str(value).strip() for index in (data.obs_names, data.var_names) for value in index):
        raise ValueError("Cell and gene identifiers cannot be empty.")
    if data.X is None:
        raise ValueError("No count matrix was found in X or the selected counts layer.")
    values = data.X.data if sparse.issparse(data.X) else np.asarray(data.X)
    validate_count_values(values)
    matrix = sparse.csr_matrix(data.X, dtype=np.float64, copy=True)
    matrix.sum_duplicates()
    matrix.eliminate_zeros()
    if (matrix.data > 2**53 - 1).any():
        raise ValueError("Combined sparse entries exceed exact integer representation in the supported numeric format.")
    obs = data.obs.copy()
    if metadata:
        frame = pd.read_csv(metadata, sep="\t" if metadata.suffix.lower() == ".tsv" else ",", dtype=str, keep_default_na=False)
        if not {"cell_id", "sample"}.issubset(frame.columns) or frame["cell_id"].duplicated().any():
            raise ValueError("Metadata needs unique cell_id rows and a sample column.")
        frame = frame.set_index("cell_id")
        if set(frame.index) != set(data.obs_names):
            raise ValueError("Metadata cell identifiers must match the matrix exactly.")
        for column in frame.columns:
            obs[column] = frame.loc[data.obs_names, column].to_numpy()
    if "sample" not in obs:
        obs["sample"] = "sample_1"
    if obs["sample"].isna().any() or obs["sample"].astype(str).str.strip().eq("").any():
        raise ValueError("Every cell must have a non-empty sample assignment.")
    obs["sample"] = obs["sample"].astype(str)
    result = ad.AnnData(matrix, obs=obs, var=data.var.copy())
    result.obs_names.name = "cell_id"
    result.var_names.name = "gene_id"
    return result


def prepare_combined_counts(sources: list[tuple[SampleInput, Path, Path | None]], progress: Callable[[str], None] | None = None) -> ad.AnnData:
    """Align matching feature sets and preserve sample, capture and original cell IDs."""
    matrices, observations = [], []
    var: pd.DataFrame | None = None
    provenance: dict[str, Any] = {}
    resolved_paths: set[Path] = set()
    for entry, path, metadata in sources:
        if progress:
            progress(f"{entry.sample_id}: loading {entry.input_path}; counts source {entry.counts_layer or 'X / count files'}. Validating raw counts and original cell IDs.")
        if path.resolve() in resolved_paths:
            raise ValueError("The same matrix cannot be loaded twice through different paths.")
        resolved_paths.add(path.resolve())
        try:
            data = prepare_counts(path, metadata, entry.counts_layer)
        except (ValueError, OSError) as error:
            raise ValueError(f"{entry.sample_id}: {error}") from error
        if data.obs["sample"].nunique() > 1:
            raise ValueError(f"{entry.sample_id}: this matrix already contains multiple samples. Load it as a single annotated matrix instead of assigning it one sample ID.")
        if "capture" in data.obs and data.obs["capture"].nunique() > 1:
            raise ValueError(f"{entry.sample_id}: this matrix already contains multiple captures. Load it as a single annotated matrix to preserve its capture assignments.")
        if var is None:
            var = data.var.copy()
        elif set(var.index) != set(data.var_names):
            raise ValueError(f"{entry.sample_id}: feature IDs differ from the first matrix. Combined QC requires matching feature sets; no genes are dropped or filled with artificial zeros. Use matching references or separate analyses.")
        data = data[:, var.index]
        if "gene_symbols" in data.var:
            symbols = data.var["gene_symbols"].astype(str)
            if "gene_symbols" in var and not var["gene_symbols"].astype(str).str.upper().equals(symbols.str.upper()):
                raise ValueError(f"{entry.sample_id}: gene symbols conflict for matching feature IDs.")
            var["gene_symbols"] = symbols
        obs = data.obs.copy()
        obs["original_cell_id"] = data.obs_names.astype(str)
        obs["sample"] = entry.sample_id
        obs["capture"] = entry.capture_id
        for key in ("donor", "condition"):
            value = getattr(entry, key)
            if value is not None:
                obs[key] = value
        obs.index = pd.Index([f"{len(entry.sample_id)}:{entry.sample_id}:{cell}" for cell in data.obs_names], name="cell_id")
        matrices.append(sparse.csr_matrix(data.X))
        observations.append(obs)
        provenance[entry.sample_id] = {"input_path": entry.input_path, "metadata_path": entry.metadata_path or "", "counts_layer": entry.counts_layer or "", "capture": entry.capture_id, "donor": entry.donor or "", "condition": entry.condition or "", "input_cells": data.n_obs, "input_genes": data.n_vars}
        if progress:
            progress(f"{entry.sample_id}: validated {data.n_obs:,} cells and {data.n_vars:,} genes; capture {entry.capture_id}. Metadata attached; original barcodes preserved. Counts remain unnormalised.")
    if var is None:
        raise ValueError("Choose at least one sample matrix.")
    combined_obs = pd.concat(observations, axis=0, sort=False)
    if combined_obs.duplicated(["capture", "original_cell_id"]).any():
        raise ValueError("A barcode appears in more than one sample assigned to the same capture. Check capture IDs and repeated/overlapping inputs before combined QC.")
    for column in combined_obs:
        if pd.api.types.is_object_dtype(combined_obs[column].dtype) or isinstance(combined_obs[column].dtype, (pd.StringDtype, pd.CategoricalDtype)):
            combined_obs[column] = combined_obs[column].astype("string").fillna("").astype(str)
    result = ad.AnnData(sparse.vstack(matrices, format="csr"), obs=combined_obs, var=var)
    result.uns["sample_inputs"] = provenance
    if progress:
        progress(f"Combined {len(sources)} samples by matching feature IDs; no genes dropped or zero-filled. Cell IDs qualified by sample; raw count values preserved.")
    result.var_names.name = "gene_id"
    return result


def calculate_metrics(data: ad.AnnData, mt_prefix: str) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Calculate per-cell and per-gene QC without changing count values."""
    matrix = sparse.csr_matrix(data.X)
    symbols = data.var.get("gene_symbols", pd.Series(data.var_names, index=data.var_names)).astype(str)
    mitochondrial = symbols.str.upper().str.startswith(mt_prefix.upper()).to_numpy() if mt_prefix else np.zeros(data.n_vars, dtype=bool)
    total = np.asarray(matrix.sum(axis=1)).ravel()
    detected = np.diff(matrix.indptr)
    mt_counts = np.asarray(matrix[:, mitochondrial].sum(axis=1)).ravel()
    percentage = np.divide(mt_counts * 100, total, out=np.zeros_like(total), where=total > 0)
    cells = pd.DataFrame({"sample": data.obs["sample"].to_numpy(), "total_counts": total, "n_genes": detected, "pct_mt": percentage}, index=data.obs_names)
    cells.index.name = "cell_id"
    groups = gene_groups(symbols, mitochondrial)
    for group, column in (("ribosomal", "pct_ribo"), ("haemoglobin", "pct_hb")):
        group_counts = np.asarray(matrix[:, groups == group].sum(axis=1)).ravel()
        cells[column] = np.divide(group_counts * 100, total, out=np.zeros_like(total), where=total > 0)
    for column in ("cell_type", "celltype", "cell_type_annotation", "annotation"):
        if column in data.obs:
            cells["annotation__" + column] = data.obs[column].astype("string").fillna("Unlabelled").to_numpy()
    for column in data.obs:
        if column not in {"sample", "cell_type", "celltype", "cell_type_annotation", "annotation"}:
            cells["metadata__" + column] = data.obs[column].astype("string").fillna("Unlabelled").to_numpy()
    genes = pd.DataFrame({"gene_symbols": symbols.to_numpy(), "n_cells": np.asarray((matrix > 0).sum(axis=0)).ravel(), "total_counts": np.asarray(matrix.sum(axis=0)).ravel(), "mitochondrial": mitochondrial}, index=data.var_names)
    genes.index.name = "gene_id"
    genes["gene_group"] = groups
    summary: dict[str, Any] = {"n_cells": data.n_obs, "n_genes": data.n_vars, "mt_genes": int(mitochondrial.sum()), "samples": {}, "warnings": ["Ambient RNA and empty-droplet cell calling are not assessed. Doublet scoring is optional and reported separately."]}
    if not mitochondrial.any():
        summary["warnings"].append("No mitochondrial genes matched the prefix. Mitochondrial filtering is unavailable; check gene symbols and prefix.")
    if (total == 0).any():
        summary["warnings"].append(f"{int((total == 0).sum())} cells have zero counts; review their exclusion.")
    for sample, frame in cells.groupby("sample", sort=True):
        metrics: dict[str, Any] = {"n_cells": len(frame)}
        for name in ("total_counts", "n_genes", "pct_mt", "pct_ribo", "pct_hb"):
            values = frame[name].to_numpy()
            counts, edges = np.histogram(values, bins=48)
            metrics[name] = {"quantiles": dict(zip(("min", "p01", "p05", "median", "p95", "p99", "max"), [float(v) for v in np.quantile(values, [0, .01, .05, .5, .95, .99, 1])])), "histogram": {"counts": counts.tolist(), "edges": edges.tolist()}}
        summary["samples"][str(sample)] = metrics
    return cells, genes, summary


class FilterContext:
    """Expose only the curated filtering operations to validated generated code."""

    def __init__(self, data: ad.AnnData, cells: pd.DataFrame, remove_doublets: bool = False) -> None:
        """Initialise exclusion tracking for the immutable imported matrix."""
        self.data = data
        self.cells = cells.copy()
        self.cells["exclusion_reason"] = ""
        self.cell_mask = np.ones(data.n_obs, dtype=bool)
        self.gene_mask = np.ones(data.n_vars, dtype=bool)
        self.gene_prevalence = np.zeros(data.n_vars, dtype=np.int64)
        if remove_doublets:
            if "predicted_doublet" not in cells:
                raise ValueError("Doublet removal requires saved doublet calls.")
            failed = cells["predicted_doublet"].to_numpy(dtype=bool)
            self.cell_mask[failed] = False
            self.cells.loc[failed, "exclusion_reason"] = "doublet;"

    def apply_sample(self, sample: str, min_genes: int | None, max_genes: int | None, min_counts: float | None, max_counts: float | None, max_pct_mt: float | None) -> None:
        """Apply inclusive sample-specific bounds and record every failed criterion."""
        selected = self.cells["sample"].eq(sample).to_numpy()
        criteria = (("min_genes", "n_genes", min_genes, True), ("max_genes", "n_genes", max_genes, False), ("min_counts", "total_counts", min_counts, True), ("max_counts", "total_counts", max_counts, False), ("max_pct_mt", "pct_mt", max_pct_mt, False))
        for name, column, value, lower in criteria:
            if value is None:
                continue
            failed = selected & ((self.cells[column].to_numpy() < value) if lower else (self.cells[column].to_numpy() > value))
            self.cell_mask[failed] = False
            self.cells.loc[failed, "exclusion_reason"] += name + ";"

    def filter_genes(self, min_cells: int | None) -> None:
        """Filter genes using their prevalence among retained cells only."""
        self.gene_prevalence = np.asarray((self.data.X[self.cell_mask] > 0).sum(axis=0)).ravel()
        if min_cells is not None:
            self.gene_mask = self.gene_prevalence >= min_cells


def execute_filters(code: str, data: ad.AnnData, cells: pd.DataFrame, remove_doublets: bool = False) -> FilterContext:
    """Execute previously validated literal-only template calls on curated operations."""
    context = FilterContext(data, cells, remove_doublets)
    exec(compile(code, "generated_qc.py", "exec"), {"__builtins__": {}, "qc": context})
    return context
