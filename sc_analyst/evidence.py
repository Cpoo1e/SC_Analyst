"""Measured local evidence tools for an iterative, template-constrained QC planner."""

import hashlib
import math
from pathlib import Path
from typing import Any

import anndata as ad
import numpy as np
import pandas as pd

from sc_analyst.contracts import AgentReply, CELL_FIELDS, MetricArguments, PARAMETERS, RunRequest, decision_slots, render_qc_code, validate_code
from sc_analyst.science import execute_filters
from sc_analyst.reporting import gene_groups

METRIC_UNITS = {"n_genes": "genes/cell", "total_counts": "counts/cell", "pct_mt": "percent", "pct_ribo": "percent", "pct_hb": "percent", "n_cells": "cells/gene"}


class QCEvidence:
    """Answer bounded local queries and preview candidates without changing run artifacts."""

    def __init__(self, run: Path, request: RunRequest, summary: dict[str, Any]) -> None:
        """Load saved metrics and defer loading expression counts until preview is requested."""
        self.run = run
        self.request = request
        self.summary = summary
        self.samples = list(summary["samples"])
        self.slots = decision_slots(request, summary)
        self.cells = pd.read_csv(run / "metrics" / "cells.tsv", sep="\t", index_col="cell_id", dtype={"cell_id": str, "sample": str}, keep_default_na=False)
        self.genes = pd.read_csv(run / "metrics" / "genes.tsv", sep="\t", index_col="gene_id", dtype={"gene_id": str, "gene_symbols": str}, keep_default_na=False)
        self.data: ad.AnnData | None = None
        groups = gene_groups(self.genes["gene_symbols"], self.genes["mitochondrial"].to_numpy(dtype=bool))
        self.available = {"pct_mt": bool(summary["mt_genes"]), "pct_ribo": bool((groups == "ribosomal").any()), "pct_hb": bool((groups == "haemoglobin").any())}
        self.facts: dict[str, dict[str, Any]] = {}
        self.previews: dict[str, dict[str, Any]] = {}
        self.latest_preview_code: str | None = None

    def fact(self, sample: str, metric: str, statistic: str, value: float, **details: Any) -> dict[str, Any]:
        """Assign a stable audit identifier to a finite measured statistic."""
        if not math.isfinite(value):
            raise ValueError("Evidence must be finite.")
        identifier = f"fact_{len(self.facts) + 1:05d}"
        item = {"id": identifier, "sample": sample, "metric": metric, "statistic": statistic, "value": value, "unit": METRIC_UNITS[metric], **details}
        self.facts[identifier] = item
        return item

    def initial(self) -> dict[str, Any]:
        """Provide input quantiles as descriptions, with explicit dataset context and units."""
        samples = {}
        for sample, statistics in self.summary["samples"].items():
            metrics = {}
            for metric, value in statistics.items():
                if metric == "n_cells":
                    continue
                if not self.available.get(metric, True):
                    metrics[metric] = {"available": False, "reason": "No matching feature symbols; zero placeholders are not evidence."}
                    continue
                metrics[metric] = [self.fact(sample, metric, key, float(number), population="input_cells") for key, number in value["quantiles"].items()]
            samples[sample] = {"n_input_cells": statistics["n_cells"], "metrics": metrics}
        return {"dataset_context": self.request.dataset_context.model_dump(), "samples": samples, "decision_slots": self.slots, "gene_prevalence": self.inspect_gene_prevalence(), "n_input_genes": len(self.genes), "mt_genes": self.summary["mt_genes"], "warnings": self.summary.get("warnings", []), "metric_units": METRIC_UNITS, "tools": {"inspect_metric": "sample + metric; optional percentile (0-100), or mad_multiplier + direction (min/max) + transform (identity/log1p). Returns measured distributions, associations and optional bounds; none prove poor quality.", "inspect_gene_prevalence": "No arguments. Describes detection across input cells; use preview_filters for actual prevalence after candidate cell removal.", "preview_filters": "values: object mapping EVERY decision_slots ID to a candidate number or null. Exploratory preview only; the application also previews your reasoned proposal before final validation."}}

    def inspect_metric(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Measure a requested sample distribution and optionally verify a candidate method."""
        arguments = MetricArguments.model_validate(arguments).model_dump(exclude_none=True, exclude_defaults=True)
        sample, metric = arguments["sample"], arguments["metric"]
        if sample not in self.samples:
            raise ValueError(f"inspect_metric requires a known sample; received {sample!r}, expected one of {self.samples!r}.")
        if not self.available.get(metric, True):
            return {"available": False, "reason": "No matching gene symbols; zero placeholders are not evidence."}
        frame = self.cells[self.cells["sample"].eq(sample)]
        values = frame[metric].to_numpy(dtype=float)
        median = float(np.median(values))
        mad = float(np.median(np.abs(values - median)))
        facts = [self.fact(sample, metric, "median", median, population="input_cells"), self.fact(sample, metric, "mad", mad, population="input_cells", definition="median absolute deviation, unscaled")]
        counts, edges = np.histogram(values, bins=48)
        result: dict[str, Any] = {"available": True, "n_cells": len(values), "facts": facts, "histogram": {"counts": counts.tolist(), "edges": edges.tolist()}, "caution": "Distribution tails and outlier bounds are descriptive, not validated quality or doublet labels."}
        if "percentile" in arguments:
            percentile = arguments["percentile"]
            facts.append(self.fact(sample, metric, "verified_quantile", float(np.percentile(values, percentile)), percentile=percentile, population="input_cells"))
        if "mad_multiplier" in arguments:
            multiplier = arguments["mad_multiplier"]
            direction, transform = arguments.get("direction"), arguments.get("transform", "identity")
            transformed = np.log1p(values) if transform == "log1p" else values
            centre = float(np.median(transformed))
            deviation = float(np.median(np.abs(transformed - centre)))
            if deviation == 0:
                result["mad_bound_unavailable"] = "MAD is zero; no outlier cutoff was proposed."
            else:
                bound = centre + (-1 if direction == "min" else 1) * multiplier * deviation
                bound = math.expm1(bound) if transform == "log1p" else bound
                bound = max(0., min(100., bound) if metric.startswith("pct_") else bound)
                if metric == "n_genes":
                    bound = math.floor(bound) if direction == "min" else math.ceil(bound)
                facts.append(self.fact(sample, metric, "mad_bound", float(bound), direction=direction, transform=transform, multiplier=multiplier, transformed_median=centre, transformed_mad=deviation, rounding="outward for gene-count bounds", population="input_cells"))
        associations = {}
        for other in ("n_genes", "total_counts", "pct_mt"):
            if other == metric or frame[other].nunique() <= 1 or frame[metric].nunique() <= 1:
                continue
            if other == "pct_mt" and not self.summary["mt_genes"]:
                continue
            associations[other] = float(frame[metric].corr(frame[other], method="spearman"))
        result["spearman_associations"] = associations
        return result

    def inspect_gene_prevalence(self, values: np.ndarray | None = None, population: str = "input_cells") -> dict[str, Any]:
        """Describe gene detection in the explicitly identified cell population."""
        values = self.genes["n_cells"].to_numpy(dtype=float) if values is None else values
        statistics = ("min", "p01", "p05", "median", "p95", "p99", "max")
        facts = [self.fact("*", "n_cells", key, float(value), population=population) for key, value in zip(statistics, np.quantile(values, [0, .01, .05, .5, .95, .99, 1]))]
        return {"n_genes": len(values), "zero_detection_genes": int((values == 0).sum()), "population": population, "facts": facts}

    def preview(self, code: str) -> dict[str, Any]:
        """Preview exact exclusions, reusing immutable results for unchanged candidates."""
        if code in self.previews:
            self.latest_preview_code = code
            return self.previews[code]
        plan = validate_code(code, self.samples, self.request.thresholds, self.summary["mt_genes"] > 0, self.request.disabled)
        if self.data is None:
            self.data = ad.read_h5ad(self.run / "import" / "counts.h5ad")
        context = execute_filters(code, self.data, self.cells)
        samples = {}
        for sample in self.samples:
            selected = self.cells["sample"].eq(sample).to_numpy()
            samples[sample] = {"before": int(selected.sum()), "retained": int((selected & context.cell_mask).sum()), "failed_criteria": {key: int(context.cells.loc[selected, "exclusion_reason"].str.contains(key + ";", regex=False).sum()) for key in CELL_FIELDS}}
        population = "retained_cells_for_candidate:" + hashlib.sha256(code.encode()).hexdigest()
        result = {"samples": samples, "genes_before": len(context.gene_mask), "genes_retained": int(context.gene_mask.sum()), "empty_result": not context.cell_mask.any() or not context.gene_mask.any(), "gene_prevalence": self.inspect_gene_prevalence(context.gene_prevalence, population), "resolved": plan}
        self.previews[code] = result
        self.latest_preview_code = code
        return result

    def decision_facts(self, identifier: str, code: str | None) -> dict[str, dict[str, Any]]:
        """Select a slot's measured facts, using the exact candidate population for genes."""
        slot = self.slots[identifier]
        metric = PARAMETERS[slot["parameter"]][0]
        population = "retained_cells_for_candidate:" + hashlib.sha256(code.encode()).hexdigest() if code is not None else "input_cells"
        return {fact_id: fact for fact_id, fact in self.facts.items() if fact["sample"] == slot["sample"] and fact["metric"] == metric and (slot["parameter"] != "min_cells_per_gene" or fact.get("population") == population)}

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch only named, read-only evidence tools with validated arguments."""
        reply = AgentReply.model_validate({"action": name, "arguments": arguments})
        if reply.action == "inspect_metric":
            return self.inspect_metric(reply.arguments)
        if reply.action == "inspect_gene_prevalence":
            return self.inspect_gene_prevalence()
        if reply.action == "preview_filters":
            return self.preview(render_qc_code(self.request, self.summary, reply.arguments["values"]))
        raise ValueError("finish is a planner control action and cannot be executed as an evidence tool.")
