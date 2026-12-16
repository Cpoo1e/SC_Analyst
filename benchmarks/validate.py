"""Opt-in Windows real-data validation and bounded, serial scaling measurements."""

import argparse
import ctypes as ct
import hashlib
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "results" / "validation"
sys.path.insert(0, str(ROOT))


class BasicLimits(ct.Structure):
    """Match Windows JOBOBJECT_BASIC_LIMIT_INFORMATION on x64."""

    _fields_ = [("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
                ("minimum_ws", ct.c_size_t), ("maximum_ws", ct.c_size_t), ("active", wt.DWORD),
                ("affinity", ct.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD)]


class ExtendedLimits(ct.Structure):
    """Match the Windows job memory limit and peak-commit counters."""

    _fields_ = [("basic", BasicLimits), ("io", ct.c_uint64 * 6), ("process_limit", ct.c_size_t),
                ("job_limit", ct.c_size_t), ("peak_process", ct.c_size_t), ("peak_job", ct.c_size_t)]


class MemoryCounters(ct.Structure):
    """Match Windows PROCESS_MEMORY_COUNTERS_EX for process peak RSS."""

    _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD)] + [(name, ct.c_size_t) for name in
        ("peak_ws", "ws", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile", "private")]


def memory_guard() -> tuple[Any, Any]:
    """Enforce a 7 GiB job commit ceiling, reserving headroom below the 8 GiB budget."""
    if os.name != "nt":
        raise RuntimeError("This measurement harness currently requires Windows memory counters.")
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ct.c_void_p, wt.LPCWSTR]
    kernel.CreateJobObjectW.restype = wt.HANDLE
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.SetInformationJobObject.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    kernel.QueryInformationJobObject.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.c_void_p]
    handle = kernel.CreateJobObjectW(None, None)
    limit = ExtendedLimits()
    limit.basic.flags = 0x200  # JOB_OBJECT_LIMIT_JOB_MEMORY
    limit.job_limit = 7 * 1024**3
    if not handle or not kernel.SetInformationJobObject(handle, 9, ct.byref(limit), ct.sizeof(limit)) or not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
        raise ct.WinError(ct.get_last_error())
    return kernel, handle


def memory(kernel: Any, handle: Any) -> dict[str, float]:
    """Read OS-maintained process RSS and job peak committed bytes, in MiB."""
    counters = MemoryCounters()
    counters.cb = ct.sizeof(counters)
    psapi = ct.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ct.c_void_p, wt.DWORD]
    job = ExtendedLimits()
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ct.byref(counters), counters.cb) or not kernel.QueryInformationJobObject(handle, 9, ct.byref(job), ct.sizeof(job), None):
        raise ct.WinError(ct.get_last_error())
    return {"peak_rss_mib": counters.peak_ws / 1024**2, "peak_job_commit_mib": job.peak_job / 1024**2,
            "job_limit_mib": job.job_limit / 1024**2}


def prepare() -> None:
    """Unpack bounded public fixtures and convert the author-supplied NPZ without changing counts."""
    import anndata as ad
    import pandas as pd
    from scipy import sparse
    from sc_analyst.science import sha256

    for name in ("demuxlet", "mouse_nuclei"):
        target = OUTPUT / name
        if not target.exists():
            with tarfile.open(OUTPUT / "downloads" / (name + ".tar.gz")) as archive:
                if sum(member.size for member in archive.getmembers()) > 2 * 1024**3:
                    raise ValueError("Unpacked fixture exceeds budget.")
                archive.extractall(target, filter="data")
    folder = OUTPUT / "demuxlet" / "demuxlet_PBMCs"
    counts = sparse.load_npz(folder / "GSM2560248_matrix.npz")
    genes = pd.read_csv(folder / "GSM2560248_genes.tsv", sep="\t", header=None, dtype=str)
    barcodes = pd.read_csv(folder / "GSM2560248_barcodes.tsv", header=None, dtype=str)[0]
    labels = pd.read_csv(folder / "demuxlet_calls.tsv", sep="\t", dtype=str).set_index("Barcode")
    assert labels.index.is_unique and set(labels.index) == set(barcodes)
    data = ad.AnnData(counts.tocsr(), obs=labels.loc[barcodes].copy(), var=pd.DataFrame({"gene_symbols": genes[1].to_numpy()}, index=genes[0]))
    data.obs["sample"] = "capture_1"  # Donors share one capture; never split scoring by genotype.
    data.obs_names.name = "cell_id"
    data.var_names.name = "gene_id"
    data.write_h5ad(OUTPUT / "demuxlet.h5ad")
    sources = {"demuxlet.tar.gz": "https://kleintools.hms.harvard.edu/tools/scrublet/data/demuxlet_PBMCs.tar.gz",
               "mouse_brain.h5": "https://cf.10xgenomics.com/samples/cell-exp/3.0.0/neuron_1k_v3/neuron_1k_v3_filtered_feature_bc_matrix.h5",
               "mouse_nuclei.tar.gz": "https://cf.10xgenomics.com/samples/cell-exp/2.0.1/nuclei_900/nuclei_900_filtered_gene_bc_matrices.tar.gz"}
    records = [{"file": name, "url": url, "bytes": (OUTPUT / "downloads" / name).stat().st_size,
                "sha256": sha256(OUTPUT / "downloads" / name)} for name, url in sources.items()]
    (OUTPUT / "sources.json").write_text(json.dumps(records, indent=2), encoding="utf-8")


def execute(case: dict[str, Any], kernel: Any, handle: Any) -> dict[str, Any]:
    """Run the production stage functions and independently verify retained raw values."""
    import anndata as ad
    import numpy as np
    import pandas as pd
    from scipy import sparse
    from sklearn.metrics import average_precision_score, confusion_matrix, roc_auc_score
    from sc_analyst.contracts import QC_ENGINE_VERSION, RunRequest, DoubletSettings, WorkspaceRequest, SampleInput, Thresholds
    from sc_analyst.science import prepare_counts, sha256
    from sc_analyst.storage import STAGES, environment, read_cells, read_json, verify_checkpoint, write_json
    from sc_analyst.worker import run_stage
    from sc_analyst.workspace import workspace_view

    folder = OUTPUT / "runs" / (case["name"] + "-" + str(time.time_ns()))
    folder.mkdir(parents=True, exist_ok=False)
    source = Path(case["path"])
    timings = {}
    inputs = []
    if case.get("cells"):
        started = time.perf_counter()
        base = prepare_counts(source, None, None)
        indices = np.arange(case["cells"]) % base.n_obs
        data = base[indices].copy()
        data.obs_names = [f"cell_{index:07d}" for index in range(data.n_obs)]
        data.obs["sample"] = [f"sample_{index % case.get('samples', 1):03d}" for index in range(data.n_obs)]
        source = folder / "resampled.h5ad"
        data.write_h5ad(source)
        if case.get("separate_inputs"):
            for sample in data.obs["sample"].unique():
                path = folder / (sample + ".h5ad")
                data[data.obs["sample"].eq(sample)].copy().write_h5ad(path)
                inputs.append(SampleInput(sample_id=sample, capture_id=sample, input_path=str(path)))
        del data, base
        timings["fixture_preparation"] = time.perf_counter() - started
    os.environ.update(SC_DESKTOP="1")
    settings = RunRequest(input_path="" if inputs else str(source), inputs=inputs, adaptive=[] if case.get("off") else ["min_genes", "min_counts", "max_pct_mt"],
                          thresholds=Thresholds(min_cells_per_gene=case.get("gene_prevalence")),
                          mad_scope=case.get("scope", "per_sample"),
                          doublets=DoubletSettings(mode="remove" if case.get("doublets") else "off", expected_rate=case.get("rate", 0.05)))
    manifest = {"id": case["name"], "request": settings.model_dump(), "qc_engine_version": QC_ENGINE_VERSION, "completed": []}
    write_json(folder / "run.json", manifest)
    source_hash = sha256(source) if source.is_file() else None
    peaks = {}
    for stage in STAGES:
        if stage == "doublets" and not case.get("doublets"):
            continue
        started = time.perf_counter()
        run_stage(folder, stage)
        timings[stage] = time.perf_counter() - started
        verify_checkpoint(folder / stage)
        peaks[stage] = memory(kernel, handle)
        manifest["completed"].append(stage)
        write_json(folder / "run.json", manifest)
    started = time.perf_counter()
    view = workspace_view(folder, WorkspaceRequest(display="density"))
    timings["workspace_cold"] = time.perf_counter() - started
    started = time.perf_counter()
    workspace_view(folder, WorkspaceRequest(display="density"))
    timings["workspace_warm"] = time.perf_counter() - started
    imported = ad.read_h5ad(folder / "import" / "counts.h5ad", backed="r")
    output = ad.read_h5ad(folder / "export" / "filtered_counts.h5ad", backed="r")
    cells = read_cells(folder / "preview" / "cells.tsv")
    genes = pd.read_csv(folder / "preview" / "genes.tsv", sep="\t", index_col="gene_id", dtype={"gene_id": str})
    kept_cells = cells.index[cells["retained"]]
    kept_genes = genes.index[genes["retained"]]
    assert output.obs_names.equals(kept_cells) and output.var_names.equals(kept_genes)
    for start in range(0, output.n_obs, 2048):
        expected = imported[kept_cells[start:start + 2048], kept_genes].X
        assert sparse.csr_matrix(output.X[start:start + 2048] - expected).nnz == 0
    assert view["summary"]["selected_cells"] == imported.n_obs
    if case.get("off"):
        assert output.shape == imported.shape
    if source_hash:
        assert sha256(source) == source_hash
    result = {"case": case, "run_directory": str(folder.relative_to(ROOT)), "verification": "2048-row backed blocks", "environment": environment(),
              "source_sha256": {str(file.relative_to(ROOT)): hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted((ROOT / "sc_analyst").glob("*.py"))},
              "input": {"cells": imported.n_obs, "genes": imported.n_vars, "nnz": int(imported.file["X/indices"].shape[0])},
              "retention": read_json(folder / "preview" / "summary.json"), "seconds": timings, "cumulative_peaks": peaks,
              "policy": read_json(folder / "plan" / "decision.json"), "integrity_passed": True, **memory(kernel, handle)}
    if case.get("doublets"):
        scored = read_cells(folder / "doublets" / "cells.tsv")
        truth = imported.obs["Call"].reindex(scored.index)
        valid = truth.isin(["SNG", "DBL"]) & np.isfinite(scored["doublet_score"])
        y = truth.loc[valid].eq("DBL")
        scores = scored.loc[valid, "doublet_score"]
        called = cells.loc[valid, "predicted_doublet"]
        tn, fp, fn, tp = confusion_matrix(y, called, labels=[False, True]).ravel()
        result["doublet_reference"] = {"label_source": "author-supplied Demuxlet calls; incomplete biological truth", "evaluated": int(valid.sum()),
            "unscored": int((~np.isfinite(scored["doublet_score"])).sum()), "reference_doublets": int(y.sum()), "prevalence": float(y.mean()),
            "auroc": float(roc_auc_score(y, scores)), "average_precision": float(average_precision_score(y, scores)),
            "tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp), "precision": float(tp / (tp + fp)) if tp + fp else None,
            "recall": float(tp / (tp + fn)), "scoring": read_json(folder / "doublets" / "summary.json")}
    imported.file.close()
    output.file.close()
    return result


def cases() -> list[dict[str, Any]]:
    """Define fixed validation cases and explicitly non-biological replicated scaling cases."""
    pbmc = str(ROOT / "data" / "filtered_gene_bc_matrices" / "hg19")
    real = [{"name": "pbmc_off", "path": pbmc, "off": True}, {"name": "pbmc_adaptive", "path": pbmc},
            {"name": "mouse_brain", "path": str(OUTPUT / "downloads" / "mouse_brain.h5")},
            {"name": "mouse_nuclei", "path": str(OUTPUT / "mouse_nuclei" / "filtered_gene_bc_matrices" / "mm10")},
            {"name": "demuxlet", "path": str(OUTPUT / "demuxlet.h5ad"), "doublets": True}]
    scaling = [{"name": f"scale_{count}_{samples}_{scope}", "path": pbmc, "cells": count, "samples": samples, "scope": scope}
               for count, samples, scope in [(10000, 1, "per_sample"), (30000, 1, "per_sample"), (100000, 1, "per_sample"),
                                             (30000, 10, "per_sample"), (30000, 100, "per_sample"), (30000, 100, "pooled")]]
    return real + scaling + [{"name": "pbmc_gene3", "path": pbmc, "gene_prevalence": 3},
                             {"name": "scale_inputs_10", "path": pbmc, "cells": 30000, "samples": 10, "separate_inputs": True},
                             {"name": "scale_inputs_100", "path": pbmc, "cells": 30000, "samples": 100, "separate_inputs": True},
                             {"name": "scale_brain_30000", "path": str(OUTPUT / "downloads" / "mouse_brain.h5"), "cells": 30000},
                             {"name": "demuxlet_rate0122", "path": str(OUTPUT / "demuxlet.h5ad"), "doublets": True, "rate": 0.122}]


def verify_metrics() -> None:
    """Independently recompute stored cell QC metrics from bounded raw-count row blocks."""
    import anndata as ad
    import numpy as np
    import pandas as pd
    import h5py
    from scipy import io, sparse
    from sc_analyst.storage import read_cells

    for case in cases():
        destination = OUTPUT / (case["name"] + ".json")
        result = json.loads(destination.read_text())
        if result.get("failed"):
            continue
        folder = ROOT / result["run_directory"]
        raw = ad.read_h5ad(folder / "import" / "counts.h5ad", backed="r")
        try:
            source = Path(case["path"])
            if source.is_dir():
                original = io.mmread(source / "matrix.mtx").T.tocsr()
                genes = pd.read_csv(source / "genes.tsv", sep="\t", header=None, dtype=str)[0]
                barcodes = pd.read_csv(source / "barcodes.tsv", header=None, dtype=str)[0]
            elif source.suffix == ".h5":
                with h5py.File(source, "r") as file:
                    matrix = file["matrix"]
                    original = sparse.csc_matrix((matrix["data"][:], matrix["indices"][:], matrix["indptr"][:]), shape=tuple(matrix["shape"][:])).T.tocsr()
                    genes = pd.Index(matrix["features/id"].asstr()[:])
                    barcodes = pd.Index(matrix["barcodes"].asstr()[:])
            else:
                reference = OUTPUT / "demuxlet" / "demuxlet_PBMCs"
                original = sparse.load_npz(reference / "GSM2560248_matrix.npz").tocsr()
                genes = pd.read_csv(reference / "GSM2560248_genes.tsv", sep="\t", header=None, dtype=str)[0]
                barcodes = pd.read_csv(reference / "GSM2560248_barcodes.tsv", header=None, dtype=str)[0]
            gene_positions = pd.Index(genes).get_indexer(raw.var_names)
            assert (gene_positions >= 0).all() and len(genes) == raw.n_vars
            if case.get("cells"):
                ids = raw.obs["original_cell_id"] if case.get("separate_inputs") else raw.obs_names
                positions = np.array([int(value.rsplit("_", 1)[1]) % original.shape[0] for value in ids])
            else:
                positions = pd.Index(barcodes).get_indexer(raw.obs_names)
                assert (positions >= 0).all() and len(barcodes) == raw.n_obs
            recorded = read_cells(folder / "metrics" / "cells.tsv").loc[raw.obs_names]
            mt = raw.var["gene_symbols"].str.upper().str.startswith("MT-").to_numpy()
            for start in range(0, raw.n_obs, 2048):
                block = raw.X[start:start + 2048]
                expected = original[positions[start:start + 2048]][:, gene_positions]
                assert sparse.csr_matrix(block - expected).nnz == 0
                totals = np.asarray(block.sum(axis=1)).ravel()
                detected = np.asarray((block > 0).sum(axis=1)).ravel()
                mitochondrial = np.asarray(block[:, mt].sum(axis=1)).ravel()
                percentages = np.divide(100 * mitochondrial, totals, out=np.zeros_like(totals), where=totals != 0)
                saved = recorded.iloc[start:start + 2048]
                np.testing.assert_array_equal(saved["total_counts"], totals)
                np.testing.assert_array_equal(saved["n_genes"], detected)
                np.testing.assert_allclose(saved["pct_mt"], percentages, rtol=1e-12, atol=1e-12)
            result["independent_cell_metrics_passed"] = True
            result["independent_source_counts_passed"] = True
        finally:
            raw.file.close()
        destination.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")


def main() -> None:
    """Keep raw data/results ignored and execute resource-limited cases serially."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "all", "case", "verify"])
    parser.add_argument("name", nargs="?")
    parser.add_argument("--repeat", action="store_true", help="Remeasure cases in new directories, replacing summary JSON only")
    args = parser.parse_args()
    for name, subdir in {"TEMP": "tmp", "TMP": "tmp", "NUMBA_CACHE_DIR": "numba", "MPLCONFIGDIR": "matplotlib"}.items():
        path = OUTPUT / subdir
        path.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(path)
    os.environ.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
    if args.action == "all":
        failed = False
        for case in cases():
            destination = OUTPUT / (case["name"] + ".json")
            if destination.exists() and not args.repeat:
                previous = json.loads(destination.read_text())
                if previous.get("exit_code") == 0 and previous.get("integrity_passed") and not previous.get("failed"):
                    continue
            started = time.perf_counter()
            with (OUTPUT / (case["name"] + ".log")).open("w", encoding="utf-8") as log:
                process = subprocess.run([sys.executable, "-B", str(Path(__file__)), "case", case["name"]], stdout=log, stderr=log, timeout=1800)
            record = json.loads(destination.read_text()) if destination.exists() else {"case": case, "failed": True}
            if process.returncode and not record.get("failed"):
                record = {"case": case, "failed": True, "reason": "Validation process failed. See the case log."}
            record.update(wall_seconds=time.perf_counter() - started, exit_code=process.returncode)
            destination.write_text(json.dumps(record, indent=2, allow_nan=False), encoding="utf-8")
            failed |= process.returncode != 0 or bool(record.get("failed"))
        if failed:
            raise SystemExit(1)
        return
    kernel, handle = memory_guard()
    if args.action == "verify":
        verify_metrics()
        return
    if args.action == "prepare":
        prepare()
        return
    case = next(item for item in cases() if item["name"] == args.name)
    try:
        result = execute(case, kernel, handle)
    except MemoryError:
        result = {"case": case, "failed": True, "reason": "7 GiB job commit limit or available memory exhausted", **memory(kernel, handle)}
    (OUTPUT / (case["name"] + ".json")).write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    if result.get("failed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
