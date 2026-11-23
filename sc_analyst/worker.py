"""Execute one durable QC stage in a separate scientific process."""

import html
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import QC_ENGINE_VERSION, RunRequest, TEMPLATE_VERSION, validate_code
from sc_analyst.doublets import attach_doublets, score_doublets
from sc_analyst.qc import TEMPLATE, build_policy
from sc_analyst.reporting import METRICS, build_report, html_report, threshold_rows
from sc_analyst.science import FilterContext, calculate_metrics, execute_filters, prepare_combined_counts, prepare_counts, sha256
from sc_analyst.storage import environment, read_json, seal_checkpoint, write_json


def input_path(relative: str) -> Path:
    """Resolve an existing local or public input within its read-only root."""
    relative = relative.replace("\\", "/")
    local_root = Path(os.environ.get("SC_DATA_ROOT", "data")).resolve()
    if relative == "public" or relative.startswith("public/"):
        root = Path(os.environ.get("SC_DOWNLOAD_ROOT", str(local_root / "public"))).resolve()
        relative = relative[6:].lstrip("/")
    else:
        root = local_root
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root) or not candidate.exists():
        raise ValueError("Input path must exist within the mounted data directory.")
    if candidate.is_dir():
        for entry in candidate.rglob("*"):
            if not entry.resolve().is_relative_to(root):
                raise ValueError("Input folders cannot link outside the data directory.")
    return candidate


def read_cells(path: Path) -> pd.DataFrame:
    """Read saved QC metrics without changing numeric-looking identifiers."""
    return pd.read_csv(path, sep="\t", index_col="cell_id", dtype={"cell_id": str, "sample": str}, keep_default_na=False)


def filter_context(run: Path, request: RunRequest) -> FilterContext:
    """Validate saved generated code immediately before its restricted execution."""
    data = ad.read_h5ad(run / "import" / "counts.h5ad")
    summary = read_json(run / "metrics" / "summary.json")
    code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
    validate_code(code, list(summary["samples"]), request.thresholds, summary["mt_genes"] > 0, request.disabled, request.sample_overrides)
    cells, _ = attach_doublets(run, read_cells(run / "metrics" / "cells.tsv"), request.doublets)
    return execute_filters(code, data, cells, request.doublets.mode == "remove")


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
    if stage == "import":
        sources = [(entry, input_path(entry.input_path), input_path(entry.metadata_path) if entry.metadata_path else None) for entry in request.inputs]
        if not sources:
            sources = [(None, input_path(request.input_path), input_path(request.metadata_path) if request.metadata_path else None)]
        paths: list[Path] = []
        for _, source, metadata in sources:
            paths.extend(sorted(file for file in source.rglob("*") if file.is_file()) if source.is_dir() else [source])
            if metadata and metadata not in paths:
                paths.append(metadata)
        before = {str(file): sha256(file) for file in paths}
        data = prepare_combined_counts(sources) if request.inputs else prepare_counts(sources[0][1], sources[0][2], request.counts_layer)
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
    elif stage == "metrics":
        data = ad.read_h5ad(run / "import" / "counts.h5ad")
        cells, genes, summary = calculate_metrics(data, request.mt_prefix)
        summary["loaded_samples"] = [{**entry.model_dump(), "cells": summary["samples"][entry.sample_id]["n_cells"]} for entry in request.inputs]
        cells.to_csv(work / "cells.tsv", sep="\t")
        genes.to_csv(work / "genes.tsv", sep="\t")
        write_json(work / "summary.json", summary)
        write_json(work / "report.json", build_report(cells, genes, summary["mt_genes"] > 0))
    elif stage == "doublets":
        data = ad.read_h5ad(run / "import" / "counts.h5ad")
        cells, summary = score_doublets(data, request.doublets)
        cells.to_csv(work / "cells.tsv", sep="\t")
        write_json(work / "summary.json", summary)
    elif stage == "plan":
        if manifest.get("qc_engine_version") != QC_ENGINE_VERSION:
            raise ValueError("Create a revision of this legacy run to choose explicit QC settings.")
        code, provenance = build_policy(request, read_json(run / "metrics" / "summary.json"), read_cells(run / "metrics" / "cells.tsv"))
        _, doublets = attach_doublets(run, read_cells(run / "metrics" / "cells.tsv"), request.doublets)
        provenance["doublets"] = doublets
        provenance["warnings"].extend(doublets["warnings"])
        provenance["requires_review"] |= doublets["requires_review"]
        (work / "generated_qc.py").write_text(code, encoding="utf-8")
        (work / "template.py.txt").write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8")
        write_json(work / "decision.json", {"template_version": TEMPLATE_VERSION, "template_sha256": sha256(TEMPLATE), **provenance})
    elif stage == "preview":
        context = filter_context(run, request)
        original_cells, genes, metrics_summary = calculate_metrics(context.data, request.mt_prefix)
        for column in original_cells:
            if column not in context.cells:
                context.cells[column] = original_cells[column]
        context.cells["retained"] = context.cell_mask
        final_cells, _, _ = calculate_metrics(context.data[context.cell_mask, context.gene_mask], request.mt_prefix)
        for column in METRICS:
            context.cells["final_" + column] = np.nan
            context.cells.loc[final_cells.index, "final_" + column] = final_cells[column]
        context.cells.to_csv(work / "cells.tsv", sep="\t")
        genes["n_cells_after_cell_filter"] = context.gene_prevalence
        genes["total_counts_after_cell_filter"] = np.asarray(context.data.X[context.cell_mask].sum(axis=0)).ravel()
        genes["retained"] = context.gene_mask
        genes["exclusion_reason"] = np.where(context.gene_mask, "", "min_cells_per_gene")
        genes.to_csv(work / "genes.tsv", sep="\t")
        samples = {str(sample): {"before": len(frame), "retained": int(frame["retained"].sum())} for sample, frame in context.cells.groupby("sample")}
        write_json(work / "summary.json", {"cells_before": len(context.cell_mask), "cells_retained": int(context.cell_mask.sum()), "genes_before": len(context.gene_mask), "genes_retained": int(context.gene_mask.sum()), "samples": samples, "empty_result": not context.cell_mask.any() or not context.gene_mask.any()})
        report = build_report(context.cells, genes, metrics_summary["mt_genes"] > 0)
        _, report["doublets"] = attach_doublets(run, read_cells(run / "metrics" / "cells.tsv"), request.doublets)
        decision = read_json(run / "plan" / "decision.json")
        code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
        plan = validate_code(code, list(metrics_summary["samples"]), request.thresholds, metrics_summary["mt_genes"] > 0, request.disabled, request.sample_overrides)
        report["thresholds"] = threshold_rows(plan, request.model_dump(), decision, context.cells, metrics_summary["mt_genes"] > 0)
        report["thresholds"][-1]["failed_genes"] = int((~context.gene_mask).sum())
        report.update(methodology=decision.get("methodology"), dataset_context=decision.get("dataset_context", request.dataset_context.model_dump()), information_requests=decision.get("information_requests", []))
        write_json(work / "report.json", report)
        (work / "report.html").write_text(html_report(run.name, report, report["thresholds"], decision["explanation"], code), encoding="utf-8")
    elif stage == "export":
        context = filter_context(run, request)
        if not context.cell_mask.any() or not context.gene_mask.any():
            raise ValueError("Filtering leaves no cells or genes. Revise thresholds before exporting.")
        result = context.data[context.cell_mask, context.gene_mask].copy()
        for column in ("total_counts", "n_genes", "pct_mt"):
            result.obs["qc_" + column] = context.cells.loc[result.obs_names, column].to_numpy()
        for column in ("doublet_group", "doublet_score", "doublet_threshold", "doublet_status", "predicted_doublet"):
            if column in context.cells:
                result.obs["qc_" + column] = context.cells.loc[result.obs_names, column].to_numpy()
        final_cells, _, _ = calculate_metrics(result, request.mt_prefix)
        for column in METRICS:
            result.obs["qc_final_" + column] = final_cells[column].to_numpy()
        result.uns["sc_analyst"] = json.dumps({"run_id": run.name, "template": TEMPLATE_VERSION, "request": request.model_dump(), "environment": environment()})
        result.write_h5ad(work / "filtered_counts.h5ad")
        summary = read_json(run / "preview" / "summary.json")
        decision = read_json(run / "plan" / "decision.json")
        code = (run / "plan" / "generated_qc.py").read_text(encoding="utf-8")
        report_data = read_json(run / "preview" / "report.json") if (run / "preview" / "report.json").exists() else None
        report = html_report(run.name, report_data, report_data["thresholds"], decision["explanation"], code) if report_data else "<!doctype html><meta charset='utf-8'><h1>Legacy QC run</h1><pre>" + html.escape(json.dumps(summary, indent=2)) + "</pre>"
        (work / "report.html").write_text(report, encoding="utf-8")
        write_json(work / "provenance.json", {"run": manifest, "inputs": read_json(run / "import" / "inputs.json"), "decision": decision, "generated_code": code, "retention": summary, "environment": environment()})
    else:
        raise ValueError("Unknown analysis stage.")
    seal_checkpoint(work, stage, environment())
    work.rename(destination)


def main() -> None:
    """Run one coordinator-supplied stage and persist a concise failure artifact."""
    run, stage = Path(sys.argv[1]), sys.argv[2]
    try:
        run_stage(run, stage)
    except Exception as error:
        write_json(run / "failure.json", {"stage": stage, "type": type(error).__name__, "message": str(error)})
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
