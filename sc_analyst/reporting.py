"""Measured QC diagnostics and portable reports, independent of LLM interpretation."""

import html
from itertools import chain
from typing import Any

import numpy as np
import pandas as pd

from sc_analyst.contracts import PARAMETERS

METRICS = {"n_genes": "Detected genes / cell", "total_counts": "Counts / cell", "pct_mt": "Mitochondrial %", "pct_ribo": "Ribosomal %", "pct_hb": "Haemoglobin %"}
RULES = {
    "min_genes": ("n_genes", "<", "Low detected-gene count"),
    "max_genes": ("n_genes", ">", "High detected-gene count"),
    "min_counts": ("total_counts", "<", "Low total count"),
    "max_counts": ("total_counts", ">", "High total count"),
    "max_pct_mt": ("pct_mt", ">", "High mitochondrial fraction"),
}
GROUPS = {"mitochondrial": "Mitochondrial", "ribosomal": "Cytosolic ribosomal", "haemoglobin": "Haemoglobin", "other": "Other / unclassified"}
RIBOSOMAL_PATTERN = r"^(?:RP[SL]\d+[A-Z]?|RPLP[0-2]|RPSA)$"
HAEMOGLOBIN_SYMBOLS = {"HBA1", "HBA2", "HBB", "HBD", "HBE1", "HBG1", "HBG2", "HBQ1", "HBZ", "HBA-A1", "HBA-A2", "HBB-B1", "HBB-B2", "HBB-BS", "HBB-BT", "HBB-Y", "HBB-BH1", "HBB-BH2"}


def gene_groups(symbols: pd.Series, mitochondrial: np.ndarray) -> np.ndarray:
    """Classify transparent human/mouse symbol patterns without inferring gene biotypes."""
    names = symbols.astype(str).str.upper()
    ribosomal = names.str.match(RIBOSOMAL_PATTERN).to_numpy()
    haemoglobin = names.isin(HAEMOGLOBIN_SYMBOLS).to_numpy()
    return np.select([mitochondrial, ribosomal, haemoglobin], ["mitochondrial", "ribosomal", "haemoglobin"], default="other")


def distribution(values: np.ndarray, edges: np.ndarray | None = None) -> dict[str, Any]:
    """Summarise every observation with shared histogram bins and robust quantiles."""
    values = np.asarray(values, dtype=float)
    if edges is None:
        edges = np.histogram_bin_edges(values, bins=48) if len(values) else np.linspace(0, 1, 49)
    counts, _ = np.histogram(values, bins=edges)
    quantiles = dict(zip(("min", "p01", "p05", "q25", "median", "q75", "p95", "p99", "max"), [float(value) for value in np.quantile(values, [0, .01, .05, .25, .5, .75, .95, .99, 1])])) if len(values) else {}
    return {"n": len(values), "mean": float(values.mean()) if len(values) else None, "quantiles": quantiles, "histogram": {"counts": counts.tolist(), "edges": edges.tolist()}}


def threshold_rows(plan: dict[str, Any], request: dict[str, Any], decision: dict[str, Any], cells: pd.DataFrame | None = None, mt_available: bool = True) -> list[dict[str, Any]]:
    """Explain resolved rule provenance, evidence and overlapping exclusion counts."""
    rationales = {(item["sample"], item["parameter"]): item["rationale"] for item in decision.get("rationales", [])}
    structured = {(item["sample"], item["parameter"]): item for item in decision.get("rationales", [])}
    sources = {"manual": "User value", "disabled": "No filter", "adaptive_mad": "Adaptive MAD"}
    rows = []
    for sample, values in plan["samples"].items():
        frame = cells[cells["sample"].eq(sample)] if cells is not None else None
        for parameter, (metric, operator, label) in RULES.items():
            value = values[parameter]
            source = "User disabled" if parameter in request.get("disabled", []) else "User value" if request["thresholds"].get(parameter) is not None else "Local LLM"
            if decision.get("engine"):
                source = sources[structured[(sample, parameter)]["method"]]
            if parameter == "max_pct_mt" and not mt_available and source == "Local LLM":
                source = "Unavailable / disabled"
            reason = rationales.get((sample, parameter)) if source == "Local LLM" or decision.get("engine") else "Explicit user setting."
            if source == "Unavailable / disabled":
                reason = "Mitochondrial filtering is unavailable or disabled. Check matching gene symbols and the configured prefix."
            if reason is None:
                reason = "No per-threshold rationale was saved in this older run; see the original model explanation."
            failed = frame[metric].lt(value) if frame is not None and value is not None and operator == "<" else frame[metric].gt(value) if frame is not None and value is not None else None
            unique = None
            if failed is not None and "exclusion_reason" in frame:
                unique = int(frame["exclusion_reason"].eq(parameter + ";").sum())
            rows.append({"sample": sample, "parameter": parameter, "label": label, "metric": metric, "operator": operator, "value": value, "source": source, "rationale": reason, "failed_cells": int(failed.sum()) if failed is not None else None, "unique_failures": unique, "sample_cells": len(frame) if frame is not None else None, "input_median": float(frame[metric].median()) if frame is not None else None})
    parameter = "min_cells_per_gene"
    source = "User disabled" if parameter in request.get("disabled", []) else "User value" if request["thresholds"].get(parameter) is not None else "Local LLM"
    if decision.get("engine"):
        source = sources[structured[("*", parameter)]["method"]]
    rows.append({"sample": "All retained cells", "parameter": parameter, "label": "Low gene prevalence", "value": plan["min_cells"], "operator": "<", "source": source, "rationale": rationales.get(("*", parameter), "Explicit user setting." if source != "Local LLM" else "No per-threshold rationale saved; see the model explanation."), "failed_cells": None, "failed_genes": None, "unique_failures": None, "sample_cells": None, "input_median": None})
    for row in rows:
        key = ("*" if row["parameter"] == "min_cells_per_gene" else row["sample"], row["parameter"])
        item = structured.get(key, {})
        row["unit"] = PARAMETERS[row["parameter"]][1]
        row["method"] = item.get("method", "manual" if row["source"].startswith("User") else "not recorded")
        row["percentile"] = item.get("percentile")
        row["missing_information"] = item.get("missing_information", [])
        row["evidence"] = [decision["evidence"][identifier] for identifier in item.get("evidence", []) if identifier in decision.get("evidence", {})]
    if cells is not None and "doublet_group" in cells:
        removal = request.get("doublets", {}).get("mode") == "remove"
        for group, frame in cells.groupby("doublet_group", sort=True):
            thresholds = pd.to_numeric(frame["doublet_threshold"], errors="coerce").dropna()
            scores = pd.to_numeric(frame["doublet_score"], errors="coerce").dropna()
            failed = int(frame["predicted_doublet"].sum()) if removal else 0
            rows.insert(len(rows) - 1, {"sample": "Library " + str(group), "parameter": "doublet", "label": "Predicted doublet" if removal else "Doublet scores (no removal)",
                "metric": "doublet_score", "operator": ">", "value": float(thresholds.iloc[0]) if len(thresholds) else None,
                "source": "Scrublet removal" if removal else "Scrublet score only", "rationale": "Calls are predictions from raw counts within this capture/library group. Unassessed cells remain retained by this rule; inspect the doublet section for coverage and warnings.",
                "failed_cells": failed, "unique_failures": int(frame["exclusion_reason"].eq("doublet;").sum()) if removal and "exclusion_reason" in frame else 0,
                "sample_cells": len(frame), "input_median": float(scores.median()) if len(scores) else None, "unit": "score", "method": "scrublet", "percentile": None, "missing_information": [], "evidence": []})
    return rows


def build_report(cells: pd.DataFrame, genes: pd.DataFrame, mt_available: bool) -> dict[str, Any]:
    """Aggregate measured retention, categories, annotations and distributions for all cells."""
    filtered = "retained" in cells
    keep = cells["retained"].to_numpy(dtype=bool) if filtered else np.ones(len(cells), dtype=bool)
    gene_keep = genes["retained"].to_numpy(dtype=bool) if "retained" in genes else np.ones(len(genes), dtype=bool)
    groups = genes["gene_group"].to_numpy() if "gene_group" in genes else gene_groups(genes["gene_symbols"], genes["mitochondrial"].to_numpy(dtype=bool))
    report: dict[str, Any] = {"version": 1, "filtered": filtered, "mt_available": mt_available, "samples": {}, "gene_categories": [], "annotations": [], "reason_combinations": [], "top_removed_genes": [], "top_expressed_genes": [], "notes": ["Gene categories are human/mouse symbol-pattern matches, not validated gene biotypes; unrecognised identifiers remain unclassified.", "Low/high-count flags do not prove that cells are dead, damaged or doublets.", "Supplied cell-type labels are reported as provided; QC does not infer cell identities.", "Rule failure counts overlap; a cell can fail several criteria. Unique failures count cells failing only that rule.", "Mitochondrial, ribosomal and haemoglobin genes are not automatically removed as categories."]}
    report["after_basis"] = "Final matrix after cell and gene filtering" if "final_total_counts" in cells else "Retained cells before gene filtering (legacy checkpoint)" if filtered else "Filtering has not run yet"
    report["notes"].append("Percentages for zero-count cells are stored as zero to avoid division by zero; this does not indicate good quality.")
    report["flags"] = []
    report["gene_group_rules"] = {"mitochondrial": "Configured case-insensitive prefix; see the saved run request.", "ribosomal_regex": RIBOSOMAL_PATTERN, "haemoglobin_symbols": sorted(HAEMOGLOBIN_SYMBOLS), "precedence": ["mitochondrial", "ribosomal", "haemoglobin", "other"]}
    report["metric_availability"] = {"n_genes": True, "total_counts": True, "pct_mt": mt_available, "pct_ribo": bool((groups == "ribosomal").any()), "pct_hb": bool((groups == "haemoglobin").any())}
    for metric, available in report["metric_availability"].items():
        if not available:
            report["notes"].append(f"{METRICS[metric]} is unavailable because no matching symbols were identified. Stored zero values do not establish biological absence.")
    for sample, frame in chain([("", cells)], cells.groupby("sample", sort=True)):
        retained = frame[frame["retained"]] if filtered else frame
        sample_report: dict[str, Any] = {"before": len(frame), "retained": len(retained) if filtered else None, "removed": len(frame) - len(retained) if filtered else None, "metrics": {}}
        for metric in METRICS:
            if metric not in frame:
                continue
            final = "final_" + metric
            after_values = retained[final if final in retained else metric].to_numpy() if filtered else np.array([])
            edges = np.histogram_bin_edges(np.concatenate([frame[metric].to_numpy(), after_values]), bins=48)
            before = distribution(frame[metric].to_numpy(), edges)
            after = distribution(after_values, edges) if filtered else None
            sample_report["metrics"][metric] = {"before": before, "after": after}
        sample_report["input_counts"] = float(frame["total_counts"].sum())
        sample_report["retained_counts_before_gene_filter"] = float(retained["total_counts"].sum()) if filtered else None
        sample_report["final_counts"] = float(retained["final_total_counts"].sum()) if filtered and "final_total_counts" in retained else None
        sample_report["zero_count_cells"] = int(frame["total_counts"].eq(0).sum())
        if "doublet_status" in frame:
            sample_report["doublet_rule"] = {"parameter": "doublet", "label": "Doublet exclusions", "sample_cells": len(frame), "failed_cells": int(frame["exclusion_reason"].str.contains("doublet;", regex=False).sum()) if filtered else None, "unique_failures": int(frame["exclusion_reason"].eq("doublet;").sum()) if filtered else None}
        if sample:
            report["samples"][str(sample)] = sample_report
        else:
            report["combined"] = sample_report
        if sample and filtered and not len(retained):
            report["flags"].append(f"All {len(frame)} input cells were removed from sample {sample}.")
    if filtered and "final_total_counts" in cells:
        empty_retained = int(cells.loc[keep, "final_total_counts"].eq(0).sum())
        if empty_retained:
            report["flags"].append(f"{empty_retained} retained cells have zero counts after gene filtering. Cell thresholds are not automatically reapplied; review gene filtering before export.")
    input_counts = float(genes["total_counts"].sum())
    remaining_column = "total_counts_after_cell_filter" if "total_counts_after_cell_filter" in genes else "total_counts"
    after_cell_counts = float(cells.loc[keep, "total_counts"].sum()) if filtered else None
    final_counts = float(genes.loc[gene_keep, remaining_column].sum()) if filtered and "total_counts_after_cell_filter" in genes else None
    report["totals"] = {"cells_before": len(cells), "cells_retained": int(keep.sum()) if filtered else None, "genes_before": len(genes), "genes_retained": int(gene_keep.sum()) if filtered else None, "input_counts": input_counts, "counts_after_cell_filter": after_cell_counts, "final_counts": final_counts, "counts_removed_with_cells": input_counts - after_cell_counts if filtered else None, "counts_removed_with_genes": after_cell_counts - final_counts if final_counts is not None else None, "zero_count_cells": int(cells["total_counts"].eq(0).sum()), "unexpressed_genes": int(genes["n_cells"].eq(0).sum())}
    for group, label in GROUPS.items():
        selected = groups == group
        report["gene_categories"].append({"group": group, "label": label, "before": int(selected.sum()), "retained": int((selected & gene_keep).sum()) if filtered else None, "removed": int((selected & ~gene_keep).sum()) if filtered else None, "input_counts": float(genes.loc[selected, "total_counts"].sum()), "final_counts": float(genes.loc[selected & gene_keep, remaining_column].sum()) if final_counts is not None else None})
    if filtered:
        report["reason_combinations"] = [{"reasons": str(reason).strip(";"), "cells": int(count)} for reason, count in cells.loc[~keep, "exclusion_reason"].value_counts().items()]
        removed = genes.loc[~gene_keep].sort_values("total_counts", ascending=False).head(25)
        report["top_removed_genes"] = [{"gene_id": str(index), "symbol": str(row["gene_symbols"]), "input_counts": float(row["total_counts"]), "cells_before": int(row["n_cells"]), "cells_after_cell_filter": int(row["n_cells_after_cell_filter"])} for index, row in removed.iterrows()]
    for column in cells.columns:
        if not column.startswith("annotation__"):
            continue
        for (sample, label), frame in cells.groupby(["sample", column], dropna=False):
            retained = int(frame["retained"].sum()) if filtered else None
            report["annotations"].append({"column": column.removeprefix("annotation__"), "sample": str(sample), "label": str(label), "before": len(frame), "retained": retained, "removed": len(frame) - retained if filtered else None})
    for index, row in genes.nlargest(20, "total_counts").iterrows():
        report["top_expressed_genes"].append({"gene_id": str(index), "symbol": str(row["gene_symbols"]), "counts": float(row["total_counts"]), "fraction_pct": float(row["total_counts"] / input_counts * 100) if input_counts else 0})
    x, y = np.log10(cells["total_counts"].to_numpy() + 1), np.log10(cells["n_genes"].to_numpy() + 1)
    heatmap, xedges, yedges = np.histogram2d(x, y, bins=32)
    report["complexity_density"] = {"counts": heatmap.astype(int).tolist(), "xedges": xedges.tolist(), "yedges": yedges.tolist()}
    ranked = np.sort(cells["total_counts"].to_numpy())[::-1]
    positions = np.unique(np.geomspace(1, len(ranked), min(256, len(ranked))).astype(int)) - 1
    report["ranked_counts"] = {"rank": (positions + 1).tolist(), "counts": ranked[positions].tolist(), "total_cells": len(ranked)}
    prevalence_before = genes["n_cells"].to_numpy()
    prevalence_after = genes.loc[gene_keep, "n_cells_after_cell_filter"].to_numpy() if filtered else np.array([])
    prevalence_edges = np.histogram_bin_edges(np.concatenate([prevalence_before, prevalence_after]), bins=48)
    report["gene_prevalence"] = {"before": distribution(prevalence_before, prevalence_edges), "after": distribution(prevalence_after, prevalence_edges) if filtered else None}
    return report


def html_report(run_id: str, report: dict[str, Any], rules: list[dict[str, Any]], explanation: str, code: str) -> str:
    """Render a self-contained downloadable HTML audit without external assets."""
    def escaped(value: object) -> str:
        """Escape untrusted report content for HTML."""
        return html.escape(str(value))

    def table(headers: list[str], rows: list[list[Any]]) -> str:
        """Render escaped rows as a readable portable HTML table."""
        return "<table><thead><tr>" + "".join(f"<th>{escaped(value)}</th>" for value in headers) + "</tr></thead><tbody>" + "".join("<tr>" + "".join(f"<td>{escaped('—' if value is None else value)}</td>" for value in row) + "</tr>" for row in rows) + "</tbody></table>"

    sections = ["<!doctype html><html lang='en'><meta charset='utf-8'><title>SC_Analyst QC report</title><style>body{font:14px system-ui;max-width:1100px;margin:40px auto;padding:20px;color:#21352f}table{border-collapse:collapse;width:100%;margin:16px 0}td,th{border:1px solid #dce4dc;padding:8px;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f2;padding:16px}svg{max-width:480px;width:100%}h2{margin-top:32px}</style><body>", f"<h1>SC_Analyst QC</h1><p>Run {escaped(run_id)}</p>"]
    sections.append("<h2>Measured retention</h2>" + table(["Measure", "Value"], [[key.replace("_", " "), value] for key, value in report["totals"].items()]))
    if report.get("methodology"):
        sections.append("<h2>Dataset-specific QC approach</h2><p>" + escaped(report["methodology"]) + "</p>")
    if report.get("dataset_context"):
        sections.append(table(["Supplied context", "Value"], [[key, value] for key, value in report["dataset_context"].items()]))
    sections.extend(f"<p><strong>Information requested:</strong> {escaped(question)}</p>" for question in report.get("information_requests", []))
    sections.extend(f"<p><strong>Review:</strong> {escaped(flag)}</p>" for flag in report.get("flags", []))
    sections.append("<h2>Threshold decisions and measured impact</h2><p>Rule failure counts overlap. Model rationales are recorded interpretations, not independent scientific validation.</p>" + table(["Sample", "Rule", "Threshold", "Source", "Rationale", "Cells failing", "Only this rule"], [[row["sample"], row["label"], f"{row['operator']} {row['value']}" if row["value"] is not None else "Disabled", row["source"], row["rationale"], row["failed_cells"], row["unique_failures"]] for row in rules]))
    sections.append("<h2>Per-sample QC</h2><p>After: " + escaped(report["after_basis"]) + ". Grey = input; green = retained cells. Shared bins show observation counts.</p>")
    for sample, values in report["samples"].items():
        sections.append(f"<h3>{escaped(sample)}</h3>" + table(["Metric", "Input median", "Retained median"], [[METRICS[name], item["before"]["quantiles"].get("median"), item["after"]["quantiles"].get("median") if item["after"] else None] for name, item in values["metrics"].items() if report.get("metric_availability", {}).get(name, name != "pct_mt" or report["mt_available"])]))
        for name, item in values["metrics"].items():
            if not report.get("metric_availability", {}).get(name, name != "pct_mt" or report["mt_available"]):
                continue
            before = item["before"]["histogram"]
            after = item["after"]["histogram"] if item["after"] else None
            peak = max(before["counts"] + (after["counts"] if after else []) + [1])
            bars = ""
            for index, value in enumerate(before["counts"]):
                bars += f"<rect x='{index * 8}' y='{100 - 100 * value / peak}' width='8' height='{100 * value / peak}' fill='#dce3dc'/>"
                if after:
                    height = 100 * after["counts"][index] / peak
                    bars += f"<rect x='{index * 8}' y='{100 - height}' width='8' height='{height}' fill='#2f805b'/>"
            sections.append(f"<h4>{escaped(METRICS[name])}</h4><svg viewBox='0 0 384 100' role='img' aria-label='{escaped(METRICS[name])} histogram'>{bars}</svg><p>Range {escaped(before['edges'][0])}–{escaped(before['edges'][-1])}; peak bin {peak} observations.</p>")
    sections.append("<h2>Gene categories</h2>" + table(["Group", "Input genes", "Retained", "Removed", "Input counts", "Final counts"], [[row[key] for key in ("label", "before", "retained", "removed", "input_counts", "final_counts")] for row in report["gene_categories"]]))
    sections.append("<p>Ribosomal whole-symbol pattern: <code>" + escaped(RIBOSOMAL_PATTERN) + "</code>. Haemoglobin symbols: " + escaped(", ".join(sorted(HAEMOGLOBIN_SYMBOLS))) + ". Mitochondrial matching uses the run's configured prefix.</p>")
    sections.append("<h2>Supplied cell annotations</h2>" + table(["Column", "Sample", "Label", "Input", "Retained", "Removed"], [[row[key] for key in ("column", "sample", "label", "before", "retained", "removed")] for row in report["annotations"]]))
    sections.append("<h2>Exact exclusion combinations</h2>" + table(["Failed criteria", "Cells"], [[row["reasons"], row["cells"]] for row in report["reason_combinations"]]))
    sections.append("<h2>Highest-count removed genes</h2>" + table(["Gene ID", "Symbol", "Input counts", "Input prevalence", "Post-cell-filter prevalence"], [[row[key] for key in ("gene_id", "symbol", "input_counts", "cells_before", "cells_after_cell_filter")] for row in report["top_removed_genes"]]))
    sections.append("<h2>Most abundant input genes</h2>" + table(["Gene ID", "Symbol", "Counts", "% input counts"], [[row[key] for key in ("gene_id", "symbol", "counts", "fraction_pct")] for row in report["top_expressed_genes"]]))
    if report.get("doublets", {}).get("mode", "off") != "off":
        doublets = report["doublets"]
        rows = [
            [group, row["input_cells"], row["scored_cells"], row["threshold"], row["predicted_doublets"], row["unassessed_cells"]]
            for group, row in doublets["groups"].items()
        ]
        sections.append(
            "<h2>Optional doublet analysis</h2><p>" + escaped(doublets.get("basis", "")) + "</p>"
            + table(["Library", "Input cells", "Scored", "Threshold", "Predicted", "Unassessed"], rows)
            + "<ul>" + "".join("<li>" + escaped(warning) + "</li>" for warning in doublets["warnings"]) + "</ul>"
        )
    sections.extend([f"<h2>Recorded QC explanation</h2><pre>{escaped(explanation)}</pre>", f"<h2>Executed cell-metric and gene-filter code</h2><pre>{escaped(code)}</pre>", "<h2>Scope and interpretation</h2><ul>" + "".join(f"<li>{escaped(note)}</li>" for note in report["notes"]) + "<li>Doublets are assessed only when enabled. Ambient RNA, empty-droplet calling and biological cell-type annotation are not assessed.</li></ul></body></html>"])
    return "".join(sections)
