"""Execute one durable QC stage in a separate scientific process."""

import html
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import QC_ENGINE_VERSION, RunRequest, TEMPLATE_VERSION, validate_code
from sc_analyst.doublets import attach_doublets, score_doublets
from sc_analyst.qc import TEMPLATE, build_policy
from sc_analyst.reporting import METRICS, build_report, html_report, threshold_rows
from sc_analyst.science import FilterContext, calculate_metrics, cell_metrics, prepare_combined_counts, prepare_counts, sha256
from sc_analyst.storage import environment, read_cells, read_genes, read_json, seal_checkpoint, verify_checkpoint, write_json
from sc_analyst.activity import record_activity, record_activities
from sc_analyst.snapshots import save_selection, selection


def input_path(relative: str) -> Path:
    """Resolve mounted inputs or explicitly selected desktop files and folders."""
    relative = relative.replace("\\", "/")
    local_root = Path(os.environ.get("SC_DATA_ROOT", "data")).resolve()
    if os.environ.get("SC_DESKTOP") == "1" and Path(relative).is_absolute():
        candidate = Path(relative).resolve()
        root = candidate if candidate.is_dir() else candidate.parent
    elif relative == "public" or relative.startswith("public/"):
        root = Path(os.environ.get("SC_DOWNLOAD_ROOT", str(local_root / "public"))).resolve()
        relative = relative[6:].lstrip("/")
        candidate = (root / relative).resolve()
    else:
        root = local_root
        candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.exists():
        raise ValueError("Select an existing input file or folder." if os.environ.get("SC_DESKTOP") == "1" else "Input path must exist within the mounted data directory.")
    if candidate.is_dir():
        for entry in candidate.rglob("*"):
            if not entry.resolve().is_relative_to(root):
                raise ValueError("Input folders cannot link outside the data directory.")
    return candidate


def filter_context(run: Path, request: RunRequest) -> FilterContext:
    """Parse saved literal rules and check them against the requested settings."""
    data = ad.read_h5ad(run / "import" / "counts.h5ad")
    summary = read_json(run / "metrics" / "summary.json")
    code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
    plan = validate_code(code, list(summary["samples"]), request.thresholds, summary["mt_genes"] > 0, request.disabled, request.sample_overrides)
    cells, _ = attach_doublets(run, read_cells(run / "metrics" / "cells.tsv"), request.doublets)
    return FilterContext(plan, data, cells, request.doublets.mode == "remove")


def import_counts(work: Path, request: RunRequest, progress: Callable[[str], None]) -> None:
    """Hash and validate the selected sources before publishing raw counts."""
    progress("Importing unnormalised count matrices, not FASTQ reads. Inputs will be hashed and preserved; empty-droplet calling and ambient-RNA correction are not performed.")
    sources = [(entry, input_path(entry.input_path), input_path(entry.metadata_path) if entry.metadata_path else None) for entry in request.inputs]
    if not sources:
        sources = [(None, input_path(request.input_path), input_path(request.metadata_path) if request.metadata_path else None)]
    paths: list[Path] = []
    for _, source, metadata in sources:
        paths.extend(sorted(file for file in source.rglob("*") if file.is_file()) if source.is_dir() else [source])
        if metadata and metadata not in paths:
            paths.append(metadata)
    before = {str(file): sha256(file) for file in paths}
    progress(f"Hashed {len(before):,} source files. " + ("Reading selected samples." if request.inputs else f"Loading {request.input_path}; counts source {request.counts_layer or 'X / count files'}."))
    data = prepare_combined_counts(sources, progress) if request.inputs else prepare_counts(sources[0][1], sources[0][2], request.counts_layer)
    progress(f"Validated {data.n_obs:,} cells and {data.n_vars:,} genes. Saving the immutable raw-count checkpoint; no expression normalisation or log transformation applied.")
    data.write_h5ad(work / "counts.h5ad")
    if any(sha256(Path(file)) != expected for file, expected in before.items()):
        raise ValueError("Input changed during import; start a new run from stable input files.")
    inputs = {"files": before, "n_cells": data.n_obs, "n_genes": data.n_vars, "counts_layer": request.counts_layer, "sample_inputs": [entry.model_dump() for entry in request.inputs]}
    public_sources = {}
    for selected_path in [entry.input_path for entry in request.inputs] or [request.input_path]:
        relative = selected_path.replace("\\", "/").split("/")
        if len(relative) >= 3 and relative[0] == "public":
            provenance = input_path("/".join(relative[:2])) / "download.json"
            if provenance.is_file():
                public_sources[selected_path] = read_json(provenance)
    if public_sources:
        inputs["public_datasets"] = public_sources
        if not request.inputs:
            inputs["public_dataset"] = public_sources[request.input_path]
    write_json(work / "inputs.json", inputs)
    progress("Source hashes rechecked successfully; original inputs are unchanged.")


def preview_filters(run: Path, work: Path, request: RunRequest, progress: Callable[[str], None]) -> None:
    """Save aligned exclusions, post-filter measurements and the review report."""
    progress("Applying saved cell rules to original input metrics, then gene prevalence across retained cells. Preview writes a new filtered result; it does not overwrite input counts.")
    context = filter_context(run, request)
    progress(f"Filter result: {int(context.cell_mask.sum()):,} / {len(context.cell_mask):,} cells and {int(context.gene_mask.sum()):,} / {len(context.gene_mask):,} genes retained.")
    metrics_summary = read_json(run / "metrics" / "summary.json")
    genes = read_genes(run / "metrics" / "genes.tsv")
    if not genes.index.equals(context.data.var_names):
        raise ValueError("QC gene IDs do not match the imported matrix.")
    if "gene_group" not in genes or not set(METRICS).issubset(context.cells):
        original_cells, genes, metrics_summary = calculate_metrics(context.data, request.mt_prefix)
        for column in original_cells:
            if column not in context.cells:
                context.cells[column] = original_cells[column]
    context.cells["retained"] = context.cell_mask
    groups = genes["gene_group"].to_numpy()
    if context.gene_mask.all():
        final_cells = cell_metrics(context.data.X, groups, context.data.obs_names).loc[context.cell_mask]
    else:
        retained = context.data[context.cell_mask, context.gene_mask]
        final_cells = cell_metrics(retained.X, groups[context.gene_mask], retained.obs_names)
    progress("Recalculated retained-cell metrics after gene filtering for comparison. Cell thresholds are not reapplied to these recalculated metrics.")
    for column in METRICS:
        context.cells["final_" + column] = np.nan
        context.cells.loc[final_cells.index, "final_" + column] = final_cells[column]
    genes["n_cells_after_cell_filter"] = context.gene_prevalence
    genes["total_counts_after_cell_filter"] = context.gene_counts
    genes["retained"] = context.gene_mask
    genes["exclusion_reason"] = np.where(context.gene_mask, "", "min_cells_per_gene")
    compact = read_json(run / "run.json").get("snapshot_format") == 1
    if compact:
        save_selection(work, context.cells, genes)
    else:
        context.cells.to_csv(work / "cells.tsv", sep="\t")
        genes.to_csv(work / "genes.tsv", sep="\t")
    samples = {str(sample): {"before": len(frame), "retained": int(frame["retained"].sum())} for sample, frame in context.cells.groupby("sample")}
    write_json(work / "summary.json", {"cells_before": len(context.cell_mask), "cells_retained": int(context.cell_mask.sum()), "genes_before": len(context.gene_mask), "genes_retained": int(context.gene_mask.sum()), "samples": samples, "empty_result": not context.cell_mask.any() or not context.gene_mask.any(), "qc_columns": export_columns(context)})
    report = build_report(context.cells, genes, metrics_summary["mt_genes"] > 0)
    decision = read_json(run / "plan" / "decision.json")
    report["doublets"] = decision.get("doublets", {"mode": "off", "groups": {}, "warnings": [], "requires_review": False})
    code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
    report["thresholds"] = threshold_rows(context.plan, request.model_dump(), decision, context.cells, metrics_summary["mt_genes"] > 0)
    report["thresholds"][-1]["failed_genes"] = int((~context.gene_mask).sum())
    report.update(methodology=decision.get("methodology"), dataset_context=decision.get("dataset_context", request.dataset_context.model_dump()), information_requests=decision.get("information_requests", []))
    write_json(work / "report.json", report)
    (work / "report.html").write_text(html_report(run.name, report, report["thresholds"], decision["explanation"], code), encoding="utf-8")


def export_columns(context: FilterContext) -> dict[str, str]:
    """Reserve a collision-free namespace for the saved revision's QC annotations."""
    columns = ("total_counts", "n_genes", "pct_mt", "doublet_group", "doublet_score",
               "doublet_threshold", "doublet_status", "predicted_doublet")
    keys = [key for key in columns if key in context.cells] + ["final_" + key for key in METRICS]
    prefix = "qc_"
    revision = 1
    while any(prefix + key in context.data.obs for key in keys):
        prefix = "sc_analyst_qc_" if revision == 1 else f"sc_analyst_{revision}_qc_"
        revision += 1
    return {key: prefix + key for key in keys}


def materialize_counts(run: Path, work: Path, request: RunRequest) -> dict[str, str]:
    """Reconstruct the matrix from verified raw counts and check against the saved selection."""
    context = filter_context(run, request)
    if (run / "preview" / "selection.npz").exists():
        if not np.array_equal(context.cell_mask, selection(run, "cells")) or not np.array_equal(context.gene_mask, selection(run, "genes")):
            raise ValueError("Recomputed filters disagree with the saved QC selection. Export stopped.")
    if not context.cell_mask.any() or not context.gene_mask.any():
        raise ValueError("Filtering leaves no cells or genes. Revise thresholds before exporting.")
    data = context.data
    matrix = data.X if context.cell_mask.all() else data.X[context.cell_mask]
    if not context.gene_mask.all():
        matrix = matrix[:, context.gene_mask]
    result = ad.AnnData(matrix, obs=data.obs.loc[context.cell_mask].copy(),
                        var=data.var.loc[context.gene_mask].copy(), uns=dict(data.uns))
    genes = read_genes(run / "metrics" / "genes.tsv")
    if not genes.index.equals(context.data.var_names):
        raise ValueError("QC gene IDs do not match the imported matrix.")
    if "gene_group" in genes:
        final_cells = cell_metrics(result.X, genes["gene_group"].to_numpy()[context.gene_mask], result.obs_names)
    else:
        final_cells, _, _ = calculate_metrics(result, request.mt_prefix)
    qc_columns = export_columns(context)
    for key, column in qc_columns.items():
        result.obs[column] = (final_cells[key[6:]] if key.startswith("final_") else context.cells.loc[result.obs_names, key]).to_numpy()
    result.uns["sc_analyst"] = json.dumps({"run_id": run.name, "template": TEMPLATE_VERSION, "request": request.model_dump(), "environment": environment(), "qc_columns": qc_columns})
    result.write_h5ad(work / "filtered_counts.h5ad")
    return qc_columns


def export_counts(run: Path, work: Path, request: RunRequest, manifest: dict[str, Any], progress: Callable[[str], None]) -> None:
    """Seal the export recipe and preserve direct exports for legacy checkpoints."""
    summary = read_json(run / "preview" / "summary.json")
    if summary.get("empty_result"):
        raise ValueError("Filtering leaves no cells or genes. Revise thresholds before exporting.")
    if manifest.get("snapshot_format") == 1:
        progress("Saving the QC selection and provenance. The filtered H5AD is generated on download.")
        qc_columns = summary["qc_columns"]
    else:
        qc_columns = materialize_counts(run, work, request)
    decision = read_json(run / "plan" / "decision.json")
    code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
    report_data = read_json(run / "preview" / "report.json") if (run / "preview" / "report.json").exists() else None
    report = html_report(run.name, report_data, report_data["thresholds"], decision["explanation"], code) if report_data else "<!doctype html><meta charset='utf-8'><h1>Legacy QC run</h1><pre>" + html.escape(json.dumps(summary, indent=2)) + "</pre>"
    (work / "report.html").write_text(report, encoding="utf-8")
    checkpoints = {stage: read_json(run / stage / "checkpoint.json") for stage in ("import", "metrics", "doublets", "plan", "preview")
                   if (run / stage / "checkpoint.json").is_file()}
    write_json(work / "provenance.json", {"run": manifest, "inputs": read_json(run / "import" / "inputs.json"),
                                          "decision": decision, "generated_code": code, "retention": summary,
                                          "environment": environment(), "checkpoints": checkpoints, "qc_columns": qc_columns})
    progress(f"Export ready: {summary['cells_retained']:,} cells and {summary['genes_retained']:,} genes. Sealing checkpoint hashes.")


def run_stage(run: Path, stage: str) -> None:
    """Produce stage artifacts in isolation and atomically publish a sealed checkpoint."""
    manifest = read_json(run / "run.json")
    request = RunRequest.model_validate(manifest["request"])
    if stage == "doublets" and request.doublets.mode == "off":
        raise ValueError("Doublet analysis is disabled for this run.")
    destination = run / stage
    if destination.exists():
        raise ValueError("A completed stage cannot be overwritten.")
    work = run / ("." + stage + "-" + uuid4().hex)
    work.mkdir()

    def progress(message: str) -> None:
        """Record a data operation without changing matrices or run manifests."""
        record_activity(run, stage, "operation", message)

    if stage == "import":
        import_counts(work, request, progress)
    elif stage == "metrics":
        progress("Calculating total counts, detected genes and gene-group percentages from raw counts. Percentages are count fractions; the expression matrix is not normalised.")
        data = ad.read_h5ad(run / "import" / "counts.h5ad")
        cells, genes, summary = calculate_metrics(data, request.mt_prefix)
        summary["loaded_samples"] = [{**entry.model_dump(), "cells": summary["samples"][entry.sample_id]["n_cells"]} for entry in request.inputs]
        cells.to_csv(work / "cells.tsv", sep="\t")
        genes.to_csv(work / "genes.tsv", sep="\t")
        write_json(work / "summary.json", summary)
        write_json(work / "report.json", build_report(cells, genes, summary["mt_genes"] > 0))
        progress(f"Metrics saved for {len(summary['samples'])} samples; {summary['mt_genes']} mitochondrial genes matched prefix {request.mt_prefix!r}.")
        for warning in summary["warnings"]:
            record_activity(run, stage, "limitation", warning, "warning")
    elif stage == "doublets":
        data = ad.read_h5ad(run / "import" / "counts.h5ad")
        progress(f"Doublet mode: {request.doublets.mode}; grouping: {request.doublets.batch_key}; expected-rate assumption: {request.doublets.expected_rate:g}. Scoring itself removes no cells.")
        cells, summary = score_doublets(data, request.doublets, progress)
        for group, details in summary["groups"].items():
            for warning in details["warnings"] + ([details["auto_threshold_warning"]] if details.get("auto_threshold_warning") else []):
                record_activity(run, stage, "warning", f"{group}: {warning}", "warning")
        cells.to_csv(work / "cells.tsv", sep="\t")
        write_json(work / "summary.json", summary)
    elif stage == "plan":
        progress("Resolving selected shared rules and sample exceptions. MAD transforms QC metrics only; it does not transform the expression matrix. Disabled rules remain off.")
        if manifest.get("qc_engine_version") != QC_ENGINE_VERSION:
            raise ValueError("Create a revision of this legacy run to choose explicit QC settings.")
        cells = read_cells(run / "metrics" / "cells.tsv")
        code, provenance = build_policy(request, read_json(run / "metrics" / "summary.json"), cells)
        _, doublets = attach_doublets(run, cells, request.doublets)
        provenance["doublets"] = doublets
        provenance["warnings"].extend(doublets["warnings"])
        provenance["requires_review"] |= doublets["requires_review"]
        (work / "generated_qc.py").write_text(code, encoding="utf-8")
        (work / "template.py.txt").write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
        write_json(work / "decision.json", {"template_version": TEMPLATE_VERSION, "template_sha256": sha256(TEMPLATE), **provenance})
        record_activities(run, [{"stage": stage, "event": "operation", "message": f"{decision['sample']} · {decision['parameter']}: {decision['value'] if decision['value'] is not None else 'Off'}. {decision['rationale']}"} for decision in provenance["rationales"]])
        for warning in provenance["warnings"]:
            record_activity(run, stage, "warning", warning, "warning")
    elif stage == "preview":
        preview_filters(run, work, request, progress)
    elif stage == "export":
        export_counts(run, work, request, manifest, progress)
    else:
        raise ValueError("Unknown analysis stage.")
    seal_checkpoint(work, stage, environment())
    work.rename(destination)


def reconstruct(run: Path, destination: Path) -> None:
    """Check the saved recipe and its complete dependencies before serving a matrix."""
    verify_checkpoint(run / "export")
    provenance = read_json(run / "export" / "provenance.json")
    if provenance["run"]["id"] != run.name:
        raise ValueError("The export belongs to a different version.")
    for name in ("import", "metrics", "doublets", "plan", "preview"):
        if name == "doublets" and name not in provenance["checkpoints"]:
            continue
        verify_checkpoint(run / name)
        if read_json(run / name / "checkpoint.json") != provenance["checkpoints"][name]:
            raise ValueError("This checkpoint differs from the saved export.")
    columns = materialize_counts(run, destination, RunRequest.model_validate(provenance["run"]["request"]))
    if columns != provenance["qc_columns"]:
        raise ValueError("The reconstructed annotations differ from the saved export.")


def main() -> None:
    """Run one coordinator-supplied stage and persist a concise failure artifact."""
    run, stage = Path(sys.argv[1]), sys.argv[2]
    try:
        if stage == "download":
            reconstruct(run, Path(sys.argv[3]))
        else:
            run_stage(run, stage)
    except Exception as error:
        target = Path(sys.argv[3]) if stage == "download" else run
        write_json(target / "failure.json", {"stage": stage, "type": type(error).__name__, "message": str(error)})
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
