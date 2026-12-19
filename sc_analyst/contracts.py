"""Validate explicit QC settings, local advice requests and restricted filtering code."""

import ast
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

CELL_FIELDS = ("min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt")
INPUT_FIELDS = ("input_path", "inputs", "metadata_path", "counts_layer", "mt_prefix")
TEMPLATE_VERSION = "qc_v2"
QC_ENGINE_VERSION = "qc_rules_v1"
PARAMETERS = {
    "min_genes": ("n_genes", "genes/cell"), "max_genes": ("n_genes", "genes/cell"),
    "min_counts": ("total_counts", "counts/cell"), "max_counts": ("total_counts", "counts/cell"),
    "max_pct_mt": ("pct_mt", "percent"), "min_cells_per_gene": ("n_cells", "cells/gene"),
}


class RunRename(BaseModel):
    """Change a display name without changing scientific inputs or run identity."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120, strict=True)

    @model_validator(mode="after")
    def check_name(self) -> "RunRename":
        """Keep names printable and suitable for a single-line history entry."""
        if not self.name.isprintable():
            raise ValueError("Run names must contain printable characters only.")
        return self


class RunRemoval(BaseModel):
    """Require confirmation scoped to the exact run selected for permanent removal."""

    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    confirmed: bool = Field(strict=True)

    @model_validator(mode="after")
    def check_confirmation(self) -> "RunRemoval":
        """Accept only an explicit affirmative boolean confirmation."""
        if not self.confirmed:
            raise ValueError("Confirm permanent run removal first.")
        return self


class ProjectRemoval(BaseModel):
    """Bind permanent deletion to the project and history the user reviewed."""

    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    latest_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    version_count: int = Field(strict=True, gt=0)
    confirmed: bool = Field(strict=True)


class DownloadRequest(BaseModel):
    """Select server-discovered files without accepting arbitrary URLs."""

    model_config = ConfigDict(extra="forbid")
    catalog_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    file_ids: list[str] = Field(min_length=1)


class DatasetContext(BaseModel):
    """Record biological context for reports and optional advice."""

    model_config = ConfigDict(extra="forbid")
    species: str | None = Field(default=None, max_length=120)
    tissue: str | None = Field(default=None, max_length=200)
    preparation: Literal["unknown", "whole_cell", "single_nucleus", "mixed"] = "unknown"
    assay: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


class Thresholds(BaseModel):
    """Specify explicit filtering bounds; null means no fixed bound."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    min_genes: int | None = Field(default=None, ge=0, strict=True)
    max_genes: int | None = Field(default=None, ge=0, strict=True)
    min_counts: float | None = Field(default=None, ge=0, strict=True)
    max_counts: float | None = Field(default=None, ge=0, strict=True)
    max_pct_mt: float | None = Field(default=None, ge=0, le=100, strict=True)
    min_cells_per_gene: int | None = Field(default=None, ge=1, strict=True)

    @model_validator(mode="after")
    def check_ranges(self) -> "Thresholds":
        """Reject inverted bounds before starting analysis."""
        for lower, upper in ((self.min_genes, self.max_genes), (self.min_counts, self.max_counts)):
            if lower is not None and upper is not None and lower > upper:
                raise ValueError("Minimum threshold cannot exceed maximum threshold.")
        return self


class DoubletSettings(BaseModel):
    """Configure optional Scrublet scoring separately from doublet removal."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["off", "score", "remove"] = "off"
    batch_key: str = Field(default="sample", min_length=1, max_length=200)
    expected_rate: float = Field(default=0.05, gt=0, lt=1, strict=True)
    threshold: float | None = Field(default=None, gt=0, lt=1, strict=True)


class SampleInput(BaseModel):
    """Identify one sample matrix and optional explicit cell/library metadata."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    sample_id: str = Field(min_length=1, max_length=200)
    input_path: str = Field(min_length=1)
    metadata_path: str | None = None
    counts_layer: str | None = None
    capture_id: str = Field(min_length=1, max_length=200)
    donor: str | None = Field(default=None, min_length=1, max_length=200)
    condition: str | None = Field(default=None, min_length=1, max_length=200)


class RunRequest(BaseModel):
    """Configure local QC independently of any language model."""

    model_config = ConfigDict(extra="forbid")
    input_path: str = ""
    inputs: list[SampleInput] = Field(default_factory=list)
    metadata_path: str | None = None
    counts_layer: str | None = None
    mt_prefix: str = "MT-"
    model: str | None = None  # Retained only for reading legacy manifests.
    dataset_context: DatasetContext = Field(default_factory=DatasetContext)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    disabled: list[Literal["min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt", "min_cells_per_gene"]] = Field(default_factory=list)
    adaptive: list[Literal["min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt"]] = Field(default_factory=list)
    mad_multiplier: float = Field(default=5.0, gt=0, strict=True)
    mad_transform: Literal["identity", "log1p"] = "log1p"
    mad_scope: Literal["per_sample", "pooled"] = "per_sample"
    sample_overrides: dict[str, dict[str, StrictInt | StrictFloat | Literal["adaptive"] | None]] = Field(default_factory=dict)
    doublets: DoubletSettings = Field(default_factory=DoubletSettings)
    pause_after_metrics: bool = True
    pause_after_preview: bool = True

    @model_validator(mode="after")
    def check_modes(self) -> "RunRequest":
        """Require one explicit mode per rule and finite adaptive settings."""
        if bool(self.input_path.strip()) == bool(self.inputs):
            raise ValueError("Choose a single input path or a list of sample matrices.")
        if self.inputs and (self.metadata_path or self.counts_layer):
            raise ValueError("Choose metadata and counts layers separately for each sample input.")
        if len({item.sample_id for item in self.inputs}) != len(self.inputs):
            raise ValueError("Every loaded sample needs a unique sample ID.")
        if len({item.input_path for item in self.inputs}) != len(self.inputs):
            raise ValueError("The same matrix cannot be loaded twice in one analysis.")
        if any(getattr(self.thresholds, name) is not None for name in self.disabled):
            raise ValueError("A threshold cannot be both fixed and disabled.")
        if any(name in self.disabled or getattr(self.thresholds, name) is not None for name in self.adaptive):
            raise ValueError("Adaptive rules cannot also have a fixed value or be disabled.")
        if len(set(self.adaptive)) != len(self.adaptive) or not math.isfinite(self.mad_multiplier):
            raise ValueError("Adaptive rules must be unique and the MAD multiplier finite.")
        for sample, values in self.sample_overrides.items():
            if not sample.strip() or not values or set(values) - set(CELL_FIELDS):
                raise ValueError("Sample overrides must name cell filtering rules and a nonblank sample.")
            Thresholds.model_validate({key: value for key, value in values.items() if value != "adaptive"})
        return self


class ChatMessage(BaseModel):
    """Keep optional advice history separate from analysis settings."""

    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class WorkspaceRequest(BaseModel):
    """Describe a read-only draft, plot population and exact geometric selection."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    settings: RunRequest | None = None
    include_distributions: bool = False
    sample: str = ""
    x: Literal["n_genes", "total_counts", "pct_mt", "pct_ribo", "pct_hb"] = "n_genes"
    y: Literal["n_genes", "total_counts", "pct_mt", "pct_ribo", "pct_hb"] = "pct_mt"
    log_x: bool = True
    log_y: bool = False
    color: str = Field(default="retention", max_length=200)
    gene_id: str | None = Field(default=None, max_length=500)
    polygon: list[tuple[float, float]] = Field(default_factory=list, max_length=1000)
    cell_id: str | None = Field(default=None, max_length=1000)
    viewport: tuple[float, float, float, float] | None = None
    display: Literal["auto", "points", "density"] = "auto"
    rule: Literal["min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt", "doublet"] | None = None
    rule_only: bool = False

    @model_validator(mode="after")
    def check_geometry(self) -> "WorkspaceRequest":
        """Reject malformed selections and nonfinite or inverted plot coordinates."""
        if self.polygon and (len(self.polygon) < 3 or self.cell_id is not None):
            raise ValueError("Select a cell or draw a polygon with at least three vertices.")
        if any(not math.isfinite(value) for point in self.polygon for value in point):
            raise ValueError("Selection coordinates must be finite.")
        if self.viewport is not None:
            x0, x1, y0, y1 = self.viewport
            if not all(math.isfinite(value) for value in (*self.viewport, x1 - x0, y1 - y0)) or x0 >= x1 or y0 >= y1:
                raise ValueError("Plot bounds must be finite and increasing.")
        return self


class AdviceRequest(BaseModel):
    """Ask a bounded question about a selected sample and saved QC checkpoint."""

    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1, max_length=160)
    question: str = Field(min_length=1, max_length=2000)
    sample: str = Field(min_length=1, max_length=500)
    history: list[ChatMessage] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def check_text(self) -> "AdviceRequest":
        """Reject empty model names, questions and history messages."""
        if not self.model.strip() or not self.question.strip() or any(not item.content.strip() for item in self.history):
            raise ValueError("Choose a local model and enter a nonblank question.")
        return self


def render_qc_code(request: RunRequest, summary: dict[str, Any], sample_values: dict[str, dict[str, int | float | None]]) -> str:
    """Render curated calls with exact sample coverage and fixed settings preserved."""
    if set(sample_values) != set(summary["samples"]):
        raise ValueError("Filtering settings must cover every sample exactly once.")
    lines = [f"qc.apply_sample({sample!r}, " + ", ".join(f"{key}={values[key]!r}" for key in CELL_FIELDS) + ")" for sample, values in sorted(sample_values.items())]
    lines.append(f"qc.filter_genes(min_cells={request.thresholds.min_cells_per_gene!r})")
    code = "\n".join(lines) + "\n"
    validate_code(code, list(summary["samples"]), request.thresholds, summary["mt_genes"] > 0, request.disabled, request.sample_overrides)
    return code


def validate_code(code: str, samples: list[str], fixed: Thresholds, mt_available: bool, disabled: list[str] | None = None, overrides: dict[str, dict[str, int | float | Literal["adaptive"] | None]] | None = None) -> dict[str, Any]:
    """Accept only literal QC calls with fixed user values preserved."""
    if len(code) > 100_000:
        raise ValueError("Generated QC code exceeds the template size budget.")
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError) as error:
        raise ValueError("Generated QC code is not valid template Python.") from error
    plan: dict[str, Any] = {"samples": {}}
    disabled = disabled or []
    overrides = overrides or {}
    known_samples = set(samples)
    if set(overrides) - known_samples:
        raise ValueError("Sample overrides must refer to samples in the dataset.")
    for index, statement in enumerate(tree.body):
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            raise ValueError("Only QC template calls are permitted.")
        call = statement.value
        if not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name) or call.func.value.id != "qc":
            raise ValueError("Calls must target the curated qc API.")
        if any(keyword.arg is None for keyword in call.keywords):
            raise ValueError("Expanded keyword arguments are not permitted.")
        values: dict[str, Any] = {}
        for keyword in call.keywords:
            if keyword.arg in values or not isinstance(keyword.value, ast.Constant):
                raise ValueError("Each parameter must appear once as a literal.")
            values[keyword.arg] = keyword.value.value
        if call.func.attr == "apply_sample":
            if "min_cells" in plan or len(call.args) != 1 or not isinstance(call.args[0], ast.Constant):
                raise ValueError("Apply samples before the final gene-filter call.")
            sample = call.args[0].value
            if not isinstance(sample, str) or sample not in known_samples or sample in plan["samples"]:
                raise ValueError("Every known sample must be processed exactly once.")
            if set(values) != set(CELL_FIELDS):
                raise ValueError("Sample calls must specify every cell threshold.")
            for key, value in values.items():
                if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                    raise ValueError("Thresholds must be finite non-negative numbers or None.")
                if key.endswith("genes") and value is not None and type(value) is not int:
                    raise ValueError("Gene-count thresholds must be integers.")
                sample_override = overrides.get(sample, {})
                locked = sample_override.get(key, getattr(fixed, key))
                if locked != "adaptive" and (locked is not None or key in sample_override) and locked != value:
                    raise ValueError(f"The filtering code changed the user-specified {key}.")
                if key in disabled and key not in sample_override and value is not None:
                    raise ValueError(f"The filtering code enabled the disabled {key}.")
            Thresholds(**values)
            if not mt_available and values["max_pct_mt"] is not None:
                raise ValueError("No mitochondrial genes matched; disable mitochondrial filtering or correct the prefix.")
            plan["samples"][sample] = values
        elif call.func.attr == "filter_genes":
            if call.args or set(values) != {"min_cells"} or index != len(tree.body) - 1:
                raise ValueError("The final call must be filter_genes(min_cells=...).")
            value = values["min_cells"]
            if value is not None and (type(value) is not int or value < 1):
                raise ValueError("Gene prevalence must be a positive integer or None.")
            if fixed.min_cells_per_gene is not None and fixed.min_cells_per_gene != value:
                raise ValueError("The filtering code changed the user-specified gene filter.")
            if "min_cells_per_gene" in disabled and value is not None:
                raise ValueError("The filtering code enabled the disabled gene filter.")
            plan["min_cells"] = value
        else:
            raise ValueError("Unknown QC template operation.")
    if set(plan["samples"]) != known_samples or "min_cells" not in plan:
        raise ValueError("The script must process all samples and finish with gene filtering.")
    return plan
