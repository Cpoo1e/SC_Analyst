"""Validate user parameters and the executable subset of generated QC Python."""

import ast
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CELL_FIELDS = ("min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt")
TEMPLATE_VERSION = "qc_v2"
PARAMETERS = {
    "min_genes": ("n_genes", "genes/cell"), "max_genes": ("n_genes", "genes/cell"),
    "min_counts": ("total_counts", "counts/cell"), "max_counts": ("total_counts", "counts/cell"),
    "max_pct_mt": ("pct_mt", "percent"), "min_cells_per_gene": ("n_cells", "cells/gene"),
}
CONTEXT_QUESTIONS = {
    "species": "What is the species of the sample?",
    "tissue": "What is the tissue type of the sample?",
    "preparation": "What is the preparation method of the sample?",
    "assay": "What is the assay used for the experiment?",
}


def normalize_information_requests(requests: list[str]) -> list[str]:
    """Expand known context labels and reject blank or placeholder requests."""
    placeholders = {key.replace("_", " ") for key in PARAMETERS} | {"notes", "context", "more data", "more information", "unknown", "n/a"}
    result = []
    for request in requests:
        normalized = request.strip().casefold().replace("_", " ").rstrip("?.! ")
        question = CONTEXT_QUESTIONS.get(normalized)
        if question is None and (not normalized or normalized in placeholders):
            raise ValueError("Information requests must be specific questions or next steps, not parameter names or placeholders.")
        question = question or request.strip()
        if question not in result:
            result.append(question)
    return result


class DatasetContext(BaseModel):
    """Capture user-supplied biological context without inferring missing details."""

    model_config = ConfigDict(extra="forbid")
    species: str | None = Field(default=None, max_length=120)
    tissue: str | None = Field(default=None, max_length=200)
    preparation: Literal["unknown", "whole_cell", "single_nucleus", "mixed"] = "unknown"
    assay: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


class QCDecision(BaseModel):
    """Hold model reasoning and a value for an application-owned decision slot."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    value: float | None = Field(ge=0, strict=True)
    method: Literal["direct", "quantile", "mad", "no_filter", "investigate", "insufficient_evidence"]
    rationale: str = Field(min_length=1)
    evidence: list[str]
    missing_information: list[str] = Field(description="Specific questions or investigation steps; use [] when none. Never use bare field names or repeat the rationale.")
    percentile: float | None = Field(ge=0, le=100, strict=True)

    @model_validator(mode="after")
    def check_abstention(self) -> "QCDecision":
        """Keep uncertain or investigative decisions from silently applying a bound."""
        abstaining = self.method in {"no_filter", "investigate", "insufficient_evidence"}
        if abstaining != (self.value is None):
            raise ValueError("Abstentions require null; threshold methods require a numeric value.")
        if self.method in {"insufficient_evidence", "investigate"} and not self.missing_information:
            raise ValueError("Insufficient evidence or investigation must identify a specific question or next step.")
        self.missing_information = normalize_information_requests(self.missing_information)
        if (self.method == "quantile") != (self.percentile is not None):
            raise ValueError("Only a verified quantile decision may specify a percentile.")
        if not self.rationale.strip() or any(not item.strip() for item in self.evidence + self.missing_information):
            raise ValueError("Decision explanations and references cannot be blank.")
        return self


class QCProposal(BaseModel):
    """Describe a method and decisions keyed by application-provided identifiers."""

    model_config = ConfigDict(extra="forbid")
    explanation: str = Field(min_length=1)
    methodology: str = Field(min_length=1)
    decisions: dict[str, QCDecision]
    information_requests: list[str] = Field(description="Specific unanswered questions or next steps; use [] when none, not field names or placeholders.")

    @model_validator(mode="after")
    def check_text(self) -> "QCProposal":
        """Reject blank policy explanations and information requests."""
        if not self.explanation.strip() or not self.methodology.strip() or any(not item.strip() for item in self.information_requests):
            raise ValueError("Methodology, explanation and information requests must be non-empty text.")
        self.information_requests = normalize_information_requests(self.information_requests)
        return self


class MetricArguments(BaseModel):
    """Describe a measured cell metric and optional quantile or MAD query."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    sample: str = Field(min_length=1)
    metric: Literal["n_genes", "total_counts", "pct_mt", "pct_ribo", "pct_hb"]
    percentile: float | None = Field(default=None, ge=0, le=100)
    mad_multiplier: float | None = Field(default=None, gt=0)
    direction: Literal["min", "max"] | None = None
    transform: Literal["identity", "log1p"] = "identity"

    @model_validator(mode="after")
    def check_mad(self) -> "MetricArguments":
        """Require an explicit direction for MAD bounds without guessing missing choices."""
        if self.mad_multiplier is not None and self.direction is None:
            raise ValueError("MAD queries require direction 'min' or 'max'.")
        if self.mad_multiplier is None and (self.direction is not None or self.transform != "identity"):
            raise ValueError("direction and log1p transform require mad_multiplier.")
        return self


class PreviewArguments(BaseModel):
    """Supply candidate values keyed by application-owned decision identifiers."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    values: dict[str, float | None]


class EmptyArguments(BaseModel):
    """Require an empty object for actions that do not accept arguments."""

    model_config = ConfigDict(extra="forbid")


TOOL_ARGUMENTS: dict[str, type[BaseModel]] = {
    "inspect_metric": MetricArguments,
    "inspect_gene_prevalence": EmptyArguments,
    "preview_filters": PreviewArguments,
    "finish": EmptyArguments,
}


class AgentReply(BaseModel):
    """Select a local evidence action or request the separate final-policy response."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["inspect_metric", "inspect_gene_prevalence", "preview_filters", "finish"]
    arguments: dict[str, Any]

    @model_validator(mode="after")
    def check_action(self) -> "AgentReply":
        """Validate and normalize arguments using the selected action's typed contract."""
        self.arguments = TOOL_ARGUMENTS[self.action].model_validate(self.arguments).model_dump(exclude_none=True, exclude_defaults=True)
        return self


class Thresholds(BaseModel):
    """Represent fixed user thresholds; omitted values request model decisions."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    min_genes: int | None = Field(default=None, ge=0, strict=True)
    max_genes: int | None = Field(default=None, ge=0, strict=True)
    min_counts: float | None = Field(default=None, ge=0)
    max_counts: float | None = Field(default=None, ge=0)
    max_pct_mt: float | None = Field(default=None, ge=0, le=100)
    min_cells_per_gene: int | None = Field(default=None, ge=1, strict=True)

    @model_validator(mode="after")
    def check_ranges(self) -> "Thresholds":
        """Reject inverted threshold ranges before starting analysis."""
        for lower, upper in ((self.min_genes, self.max_genes), (self.min_counts, self.max_counts)):
            if lower is not None and upper is not None and lower > upper:
                raise ValueError("Minimum threshold cannot exceed maximum threshold.")
        return self


class RunRequest(BaseModel):
    """Describe a local input and a checkpointed QC run."""

    model_config = ConfigDict(extra="forbid")
    input_path: str = Field(min_length=1)
    metadata_path: str | None = None
    counts_layer: str | None = None
    mt_prefix: str = "MT-"
    model: str | None = None
    dataset_context: DatasetContext = Field(default_factory=DatasetContext)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    disabled: list[Literal["min_genes", "max_genes", "min_counts", "max_counts", "max_pct_mt", "min_cells_per_gene"]] = Field(default_factory=list)
    pause_after_metrics: bool = True
    pause_after_preview: bool = True

    @model_validator(mode="after")
    def check_disabled(self) -> "RunRequest":
        """Reject contradictory fixed and disabled parameter settings."""
        if any(getattr(self.thresholds, name) is not None for name in self.disabled):
            raise ValueError("A threshold cannot be both fixed and disabled.")
        return self


class PolicyFormatError(ValueError):
    """Mark malformed policy objects for correction without repeating evidence actions."""


def tool_response_schema(samples: list[str], slots: dict[str, dict[str, str]], metrics: list[str]) -> dict[str, Any]:
    """Constrain each action to its own arguments, measured metrics and exact decision IDs."""
    choices = []
    thresholds = Thresholds.model_json_schema()["properties"]
    for action, model in TOOL_ARGUMENTS.items():
        arguments = model.model_json_schema()
        if action == "inspect_metric":
            arguments["properties"]["sample"]["enum"] = samples
            arguments["properties"]["metric"]["enum"] = metrics
        elif action == "preview_filters":
            arguments["properties"]["values"] = {"type": "object", "properties": {identifier: thresholds[slot["parameter"]] for identifier, slot in slots.items()}, "required": list(slots), "additionalProperties": False}
        choices.append({"type": "object", "properties": {"action": {"type": "string", "enum": [action]}, "arguments": arguments}, "required": ["action", "arguments"], "additionalProperties": False})
    return {"anyOf": choices}


def decision_slots(request: RunRequest, summary: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Assign deterministic identifiers to available automatic sample and gene decisions."""
    slots = {}
    for parameter, value in request.thresholds.model_dump().items():
        if value is not None or parameter in request.disabled or (parameter == "max_pct_mt" and not summary["mt_genes"]):
            continue
        for sample in (["*"] if parameter == "min_cells_per_gene" else sorted(summary["samples"])):
            slots[f"decision_{len(slots) + 1:03d}"] = {"sample": sample, "parameter": parameter, "unit": PARAMETERS[parameter][1]}
    return slots


def render_qc_code(request: RunRequest, summary: dict[str, Any], values: dict[str, float | None]) -> str:
    """Bind exact decision-slot values and user settings into validated literal QC calls."""
    slots = decision_slots(request, summary)
    missing, unexpected = slots.keys() - values.keys(), values.keys() - slots.keys()
    if missing or unexpected:
        raise PolicyFormatError(f"Decision IDs must match decision_slots exactly; missing: {sorted(missing)}, unexpected: {sorted(unexpected)}.")
    samples = sorted(summary["samples"])
    cell_values = {sample: {key: getattr(request.thresholds, key) for key in CELL_FIELDS} for sample in samples}
    min_cells = request.thresholds.min_cells_per_gene
    for identifier, slot in slots.items():
        value = values[identifier]
        if value is not None:
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{identifier} requires a finite non-negative number or null.")
            if slot["parameter"] in {"min_genes", "max_genes", "min_cells_per_gene"}:
                if value != int(value):
                    raise ValueError(f"{identifier} requires a whole-number threshold or null.")
                value = int(value)
            else:
                value = float(value) if value else 0.0
        if slot["parameter"] == "min_cells_per_gene":
            min_cells = value
        else:
            cell_values[slot["sample"]][slot["parameter"]] = value
    lines = [f"qc.apply_sample({sample!r}, " + ", ".join(f"{key}={value!r}" for key, value in parameters.items()) + ")" for sample, parameters in cell_values.items()]
    lines.append(f"qc.filter_genes(min_cells={min_cells!r})")
    code = "\n".join(lines) + "\n"
    validate_code(code, samples, request.thresholds, summary["mt_genes"] > 0, request.disabled)
    return code


def validate_code(code: str, samples: list[str], fixed: Thresholds, mt_available: bool, disabled: list[str] | None = None) -> dict[str, Any]:
    """Accept only literal QC calls with fixed user values preserved."""
    if len(code) > 100_000:
        raise ValueError("Generated QC code exceeds the template size budget.")
    try:
        tree = ast.parse(code)
    except (SyntaxError, RecursionError) as error:
        raise ValueError("Generated QC code is not valid template Python.") from error
    plan: dict[str, Any] = {"samples": {}}
    disabled = disabled or []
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
            if not isinstance(sample, str) or sample not in samples or sample in plan["samples"]:
                raise ValueError("Every known sample must be processed exactly once.")
            if set(values) != set(CELL_FIELDS):
                raise ValueError("Sample calls must specify every cell threshold.")
            for key, value in values.items():
                if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
                    raise ValueError("Thresholds must be finite non-negative numbers or None.")
                if key.endswith("genes") and value is not None and type(value) is not int:
                    raise ValueError("Gene-count thresholds must be integers.")
                locked = getattr(fixed, key)
                if locked is not None and locked != value:
                    raise ValueError(f"The model changed the user-specified {key}.")
                if key in disabled and value is not None:
                    raise ValueError(f"The model enabled the disabled {key}.")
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
                raise ValueError("The model changed the user-specified gene filter.")
            if "min_cells_per_gene" in disabled and value is not None:
                raise ValueError("The model enabled the disabled gene filter.")
            plan["min_cells"] = value
        else:
            raise ValueError("Unknown QC template operation.")
    if set(plan["samples"]) != set(samples) or "min_cells" not in plan:
        raise ValueError("The script must process all samples and finish with gene filtering.")
    return plan
