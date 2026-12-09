"""Build reproducible QC policies from shared and sample-specific rules."""

import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from sc_analyst.contracts import CELL_FIELDS, PARAMETERS, QC_ENGINE_VERSION, RunRequest, render_qc_code

TEMPLATE = Path(__file__).parent / "templates" / "qc_v2.py.txt"


def build_policy(request: RunRequest, summary: dict[str, Any], cells: pd.DataFrame) -> tuple[str, dict[str, Any]]:
    """Resolve explicit, per-sample or pooled MAD rules with measured provenance."""
    samples: dict[str, dict[str, int | float | None]] = {}
    rationales = []
    evidence = {}
    warnings = []
    statistics: dict[tuple[str, str], tuple[float, float, int]] = {}
    groups = cells.groupby("sample", sort=False)
    for sample in sorted(summary["samples"]):
        frame = groups.get_group(sample)
        samples[sample] = {}
        for parameter in CELL_FIELDS:
            metric, unit = PARAMETERS[parameter]
            value = getattr(request.thresholds, parameter)
            method = "manual" if value is not None else "disabled"
            reason = "Explicit user value." if value is not None else "No filter selected; null leaves this metric unfiltered."
            identifiers = []
            override = request.sample_overrides.get(sample, {})
            if parameter in override:
                value = None if override[parameter] == "adaptive" else override[parameter]
                method = "manual" if value is not None else "disabled"
                reason = "Explicit sample-specific draft value." if value is not None else "Explicit sample-specific disabling of this bound."
            adaptive = override.get(parameter) == "adaptive" or parameter in request.adaptive and parameter not in override
            if adaptive:
                method = "adaptive_mad"
                if metric == "pct_mt" and not summary["mt_genes"]:
                    reason = "No mitochondrial genes matched. No adaptive mitochondrial bound was calculated."
                    warnings.append(f"{sample}: {reason}")
                else:
                    pooled = request.mad_scope == "pooled" and override.get(parameter) != "adaptive"
                    reference = cells if pooled else frame
                    transform = "identity" if metric == "pct_mt" else request.mad_transform
                    key = (metric, "pooled" if pooled else "sample:" + sample)
                    if key not in statistics:
                        values = reference[metric].to_numpy(dtype=float)
                        measured = np.log1p(values) if transform == "log1p" else values
                        median = float(np.median(measured))
                        mad = float(np.median(np.abs(measured - median)))
                        statistics[key] = (median, mad, len(values))
                    median, mad, reference_cells = statistics[key]
                    population = "all_input_cells" if pooled else "input_cells"
                    reference_name = f"Pooled input cells (cell-weighted, n={reference_cells})" if pooled else f"Per-sample input cells (n={reference_cells})"
                    for statistic, number in (("median", median), ("unscaled_mad", mad)):
                        identifier = f"fact_{len(evidence) + 1:05d}"
                        evidence[identifier] = {"id": identifier, "sample": "*" if pooled else sample, "metric": metric, "statistic": statistic, "value": number, "unit": f"log1p({unit})" if transform == "log1p" else unit, "population": population, "population_cells": reference_cells}
                        identifiers.append(identifier)
                    if mad == 0:
                        reason = f"{reference_name}: the {transform} metric has zero MAD; no adaptive bound is applied. Choose a user value or disable the rule."
                        warnings.append(f"{sample}, {parameter}: {reason}")
                    else:
                        direction = -1 if parameter.startswith("min_") else 1
                        bound = max(0.0, median + direction * request.mad_multiplier * mad)
                        if transform == "log1p":
                            bound = float(np.expm1(bound)) if bound < math.log(np.finfo(float).max) else math.inf
                        if not math.isfinite(bound):
                            reason = "The selected multiplier produces a non-finite bound; no adaptive bound is applied. Reduce the multiplier or choose a user value."
                            warnings.append(f"{sample}, {parameter}: {reason}")
                        else:
                            bound = min(100.0, bound) if metric == "pct_mt" else bound
                            value = (math.floor(bound) if direction < 0 else math.ceil(bound)) if parameter.endswith("genes") else float(bound)
                            reason = f"{reference_name}: {transform} median {median:.6g} {'-' if direction < 0 else '+'} {request.mad_multiplier:g} × unscaled MAD {mad:.6g}; back-transformed where needed and bounded to valid units. Gene bounds round outward. This flags distribution outliers, not confirmed poor-quality cells."
                            identifier = f"fact_{len(evidence) + 1:05d}"
                            evidence[identifier] = {"id": identifier, "sample": sample, "metric": metric, "statistic": "adaptive_bound", "value": value, "unit": unit, "population": population, "population_cells": reference_cells}
                            identifiers.append(identifier)
            samples[sample][parameter] = value
            rationales.append({"sample": sample, "parameter": parameter, "value": value, "method": method, "rationale": reason, "evidence": identifiers, "missing_information": [], "percentile": None})
    gene_value = request.thresholds.min_cells_per_gene
    rationales.append({"sample": "*", "parameter": "min_cells_per_gene", "value": gene_value, "method": "manual" if gene_value is not None else "disabled", "rationale": "User-selected minimum detection across retained cells; genes below this value are removed." if gene_value is not None else "No gene-prevalence filter selected.", "evidence": [], "missing_information": [], "percentile": None})
    code = render_qc_code(request, summary, samples)
    no_filters = request.doublets.mode != "remove" and gene_value is None and all(value is None for values in samples.values() for value in values.values())
    return code, {"engine": QC_ENGINE_VERSION, "model": None, "dataset_context": request.dataset_context.model_dump(), "mad_scope": request.mad_scope, "explanation": "QC uses shared rules and explicit sample exceptions. No language model is involved.", "methodology": "Cell bounds are inclusive and act on input metrics per sample, followed by the gene-prevalence rule across all retained cells. Shared adaptive rules use " + ("all input cells pooled with equal weight per cell; larger samples contribute more. Use only for comparable samples." if request.mad_scope == "pooled" else "each sample's own median and MAD.") + " Sample-specific adaptive exceptions always use that sample's cells. Statistics include all input cells, including samples with overrides. MAD flags statistical outliers and requires review of measured exclusions.", "rationales": rationales, "evidence": evidence, "warnings": warnings, "information_requests": [], "requires_review": bool(warnings), "no_filters_selected": no_filters}
