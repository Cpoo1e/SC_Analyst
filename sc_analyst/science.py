"""Count-matrix import and QC computations used by curated templates."""

import csv
import gzip
import hashlib
from itertools import batched
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anndata as ad
import h5py
import numpy as np
import pandas as pd
from scipy import io, sparse

from sc_analyst.contracts import CELL_FIELDS, PARAMETERS, SampleInput
from sc_analyst.reporting import gene_groups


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
    if values.dtype.kind not in "biuf":
        raise ValueError("QC requires finite, non-negative integer raw counts.")
    values = values.ravel(order="K")
    for start in range(0, values.size, 1_000_000):
        block = values[start:start + 1_000_000]
        if (block < 0).any() or (block.dtype.kind == "f" and
                               (not np.isfinite(block).all() or not np.equal(block, np.floor(block)).all())):
            raise ValueError("QC requires finite, non-negative integer raw counts. Select a counts layer for normalised .h5ad files.")
        if (block > 2**53 - 1).any():
            raise ValueError("Counts exceed exact integer representation in the supported numeric format.")


def read_counts(path: Path, layer: str | None) -> ad.AnnData:
    """Read cells-by-genes counts from supported local matrix formats."""
    if layer and path.suffix.lower() != ".h5ad":
        raise ValueError("Counts-layer selection applies only to .h5ad input.")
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
        if 2 in features and not features[2].eq("Gene Expression").all():
            data = data[:, (features[2] == "Gene Expression").to_numpy()].copy()
    elif path.suffix.lower() == ".h5ad":
        with h5py.File(path, "r") as handle:
            if layer and ("layers" not in handle or layer not in list(handle["layers"])):
                raise ValueError(f"The requested counts layer {layer!r} does not exist.")
            if handle.attrs.get("encoding-type") == "anndata":
                source = handle["layers"][layer] if layer else handle.get("X")
                if isinstance(source, h5py.Dataset) and source.ndim == 2 and source.shape[0]:
                    rows = max(1, 1_000_000 // max(1, source.shape[1]))
                    blocks = []
                    for start in range(0, source.shape[0], rows):
                        block = source[start:start + rows]
                        validate_count_values(block)
                        blocks.append(sparse.csr_matrix(block, dtype=np.float64))
                    matrix = sparse.vstack(blocks, format="csr") if len(blocks) > 1 else blocks[0]
                else:
                    matrix = ad.io.read_elem(source) if source is not None else None
                return ad.AnnData(matrix, obs=ad.io.read_elem(handle["obs"]), var=ad.io.read_elem(handle["var"]))
        # Older files can require AnnData's legacy categorical decoding.
        data = ad.read_h5ad(path)
        if layer:
            data.X = data.layers[layer]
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
                expression = features["feature_type"].asstr()[:] == "Gene Expression"
                if not expression.all():
                    data = data[:, expression].copy()
    elif path.suffix.lower() in (".csv", ".tsv"):
        separator = "\t" if path.suffix.lower() == ".tsv" else ","
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, delimiter=separator, strict=True)
            header = next(reader, [])
            if len(header) < 2 or len(set(header[1:])) != len(header[1:]) or any(not name.strip() for name in header[1:]):
                raise ValueError("CSV/TSV needs a cell-ID column and unique, non-empty gene columns.")
            identifiers, blocks = [], []
            for rows in batched((row for row in reader if row), max(1, 250_000 // len(header))):
                if any(len(row) != len(header) for row in rows):
                    raise ValueError("Each CSV/TSV row must match the number of columns in the header.")
                identifiers.extend(row[0] for row in rows)
                blocks.append(sparse.csr_matrix(np.asarray([row[1:] for row in rows], dtype=np.float64)))
        if not blocks:
            raise ValueError("The matrix must contain cells and gene-expression features.")
        matrix = sparse.vstack(blocks, format="csr") if len(blocks) > 1 else blocks[0]
        data = ad.AnnData(matrix, obs=pd.DataFrame(index=identifiers), var=pd.DataFrame(index=header[1:]))
    else:
        raise ValueError("Use a 10x MTX folder, 10x .h5, .h5ad, or cells-by-genes CSV/TSV.")
    return data


def canonical_counts(values: sparse.spmatrix | sparse.sparray | np.ndarray) -> sparse.csr_matrix:
    """Ensure each stored count represents one detected gene without mutating input."""
    matrix = sparse.csr_matrix(values, dtype=np.float64)
    if not matrix.has_canonical_format or matrix.nnz != np.count_nonzero(matrix.data):
        matrix = matrix.copy()
        matrix.sum_duplicates()
        matrix.eliminate_zeros()
    return matrix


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
    matrix = canonical_counts(data.X)
    if matrix.nnz and matrix.data.max() > 2**53 - 1:
        raise ValueError("Combined sparse entries exceed exact integer representation in the supported numeric format.")
    obs = data.obs.copy()
    if metadata:
        frame = pd.read_csv(metadata, sep="\t" if metadata.suffix.lower() == ".tsv" else ",", dtype=str, keep_default_na=False)
        if not {"cell_id", "sample"}.issubset(frame.columns) or frame["cell_id"].duplicated().any():
            raise ValueError("Metadata needs unique cell_id rows and a sample column.")
        frame = frame.set_index("cell_id")
        if set(frame.index) != set(data.obs_names):
            raise ValueError("Metadata cell identifiers must match the matrix exactly.")
        frame = frame.reindex(data.obs_names)
        for column in frame.columns:
            obs[column] = frame[column].to_numpy()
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
        resolved = path.resolve()
        if resolved in resolved_paths:
            raise ValueError("The same matrix cannot be loaded twice through different paths.")
        resolved_paths.add(resolved)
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
        elif not var.index.equals(data.var_names):
            if len(var) != data.n_vars or not var.index.isin(data.var_names).all():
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
    combined = matrices[0] if len(matrices) == 1 else sparse.vstack(matrices, format="csr")
    result = ad.AnnData(combined, obs=combined_obs, var=var)
    result.uns["sample_inputs"] = provenance
    if progress:
        progress(f"Combined {len(sources)} samples by matching feature IDs; no genes dropped or zero-filled. Cell IDs qualified by sample; raw count values preserved.")
    result.var_names.name = "gene_id"
    return result


def cell_metrics(matrix: sparse.csr_matrix, groups: np.ndarray, index: pd.Index) -> pd.DataFrame:
    """Calculate original or post-filter cell metrics on canonical raw counts."""
    total = np.asarray(matrix.sum(axis=1)).ravel()
    cells = pd.DataFrame({"total_counts": total, "n_genes": np.diff(matrix.indptr)}, index=index)
    for group, column in (("mitochondrial", "pct_mt"), ("ribosomal", "pct_ribo"), ("haemoglobin", "pct_hb")):
        group_counts = np.asarray(matrix[:, groups == group].sum(axis=1)).ravel()
        cells[column] = np.divide(group_counts * 100.0, total, out=np.zeros(len(total)), where=total > 0)
    return cells


def gene_totals(matrix: sparse.csr_matrix, keep: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Count detections and sum canonical counts in row blocks without a full retained copy."""
    prevalence = np.zeros(matrix.shape[1], dtype=np.int64)
    counts = np.zeros(matrix.shape[1], dtype=np.float64)
    for start in range(0, matrix.shape[0], 2048):
        stop = start + 2048
        if keep is None or keep[start:stop].all():
            left, right = matrix.indptr[start], matrix.indptr[min(stop, matrix.shape[0])]
            indices, values = matrix.indices[left:right], matrix.data[left:right]
        else:
            block = matrix[start + np.flatnonzero(keep[start:stop])]
            indices, values = block.indices, block.data
        prevalence += np.bincount(indices, minlength=matrix.shape[1])
        counts += np.bincount(indices, weights=values, minlength=matrix.shape[1])
    return prevalence, counts


def calculate_metrics(data: ad.AnnData, mt_prefix: str) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Calculate per-cell and per-gene QC without changing count values."""
    matrix = canonical_counts(data.X)
    symbols = data.var.get("gene_symbols", pd.Series(data.var_names, index=data.var_names)).astype(str)
    mitochondrial = symbols.str.upper().str.startswith(mt_prefix.upper()).to_numpy() if mt_prefix else np.zeros(data.n_vars, dtype=bool)
    groups = gene_groups(symbols, mitochondrial)
    cells = cell_metrics(matrix, groups, data.obs_names)
    cells.insert(0, "sample", data.obs["sample"].to_numpy())
    cells.index.name = "cell_id"
    total = cells["total_counts"].to_numpy()
    for column in ("cell_type", "celltype", "cell_type_annotation", "annotation"):
        if column in data.obs:
            cells["annotation__" + column] = data.obs[column].astype("string").fillna("Unlabelled").to_numpy()
    for column in data.obs:
        if column not in {"sample", "cell_type", "celltype", "cell_type_annotation", "annotation"}:
            cells["metadata__" + column] = data.obs[column].astype("string").fillna("Unlabelled").to_numpy()
    prevalence, counts = gene_totals(matrix)
    genes = pd.DataFrame({"gene_symbols": symbols.to_numpy(), "n_cells": prevalence, "total_counts": counts, "mitochondrial": mitochondrial}, index=data.var_names)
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


def cell_failures(cells: pd.DataFrame, plan: dict[str, Any], remove_doublets: bool) -> dict[str, np.ndarray]:
    """Resolve identical inclusive bounds for the interactive workspace and saved filters."""
    failures = {}
    for parameter in CELL_FIELDS:
        limits = {sample: values[parameter] for sample, values in plan["samples"].items()}
        if all(value is None for value in limits.values()):
            failures[parameter] = np.zeros(len(cells), dtype=bool)
            continue
        bounds = cells["sample"].map(limits).to_numpy(dtype=float, na_value=np.nan)
        values = cells[PARAMETERS[parameter][0]].to_numpy(dtype=float)
        failures[parameter] = values < bounds if parameter.startswith("min_") else values > bounds
    if remove_doublets:
        if "predicted_doublet" not in cells:
            raise ValueError("Doublet removal requires saved doublet calls.")
        failures["doublet"] = cells["predicted_doublet"].to_numpy(dtype=bool)
    return failures


class FilterContext:
    """Apply a validated plan and retain all exclusion reasons in checkpoint order."""

    def __init__(self, plan: dict[str, Any], data: ad.AnnData, cells: pd.DataFrame, remove_doublets: bool = False) -> None:
        """Align cell identities before applying masks to the immutable count matrix."""
        if not cells.index.is_unique or not cells.index.equals(data.obs_names) or not np.array_equal(cells["sample"], data.obs["sample"]):
            raise ValueError("QC cell IDs or sample assignments do not match the imported matrix.")
        self.data = data
        self.plan = plan
        self.cells = cells.copy(deep=False)
        failures = cell_failures(cells, plan, remove_doublets)
        self.cell_mask = ~np.logical_or.reduce(list(failures.values()))
        self.cells["exclusion_reason"] = np.where(failures.pop("doublet"), "doublet;", "") if remove_doublets else ""
        for name, failed in failures.items():
            if failed.any():
                self.cells.loc[failed, "exclusion_reason"] += name + ";"
        self.gene_prevalence, self.gene_counts = gene_totals(data.X, self.cell_mask)
        minimum = plan["min_cells"]
        self.gene_mask = self.gene_prevalence >= minimum if minimum is not None else np.ones(data.n_vars, dtype=bool)
