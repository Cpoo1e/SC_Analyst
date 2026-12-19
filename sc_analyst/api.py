"""Serve the local browser interface and durable QC project API."""

import os
import re
import secrets
from copy import deepcopy
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pandas as pd

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sc_analyst import __version__
from sc_analyst.contracts import AdviceRequest, DownloadRequest, ProjectRemoval, RunRequest, RunRename, RunRemoval, WorkspaceRequest, validate_code
from sc_analyst.doublets import attach_doublets
from sc_analyst.dataset_client import dataset_request
from sc_analyst.activity import read_activity
from sc_analyst.exploration import find_genes, gene_profile
from sc_analyst.llm import ask_adviser, local_models
from sc_analyst.runs import RunManager
from sc_analyst.reporting import build_report, threshold_rows
from sc_analyst.storage import STAGES, read_cells, read_genes, read_json, verify_checkpoint
from sc_analyst.snapshots import table_chunks
from sc_analyst.worker import input_path
from sc_analyst.workspace import sample_comparison, workspace_view, workspace_metrics

STATIC = Path(__file__).parent / "static"
manager: RunManager | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Recover local run manifests and stop workers on server shutdown."""
    global manager
    manager = RunManager(Path(os.environ.get("SC_RUN_ROOT", "results")))
    try:
        yield
    finally:
        manager.shutdown()
        manager = None


app = FastAPI(title="SC_Analyst", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])


@app.middleware("http")
async def local_requests(request: Request, call_next: Any) -> Any:
    """Authenticate desktop requests and reject unsafe browser origins."""
    token = os.environ.get("SC_DESKTOP_TOKEN")
    if token and not secrets.compare_digest(request.headers.get("x-sc-desktop-token", ""), token):
        return JSONResponse({"detail": "This desktop session is private."}, status_code=401)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin writes are not allowed."}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Cross-site writes are not allowed."}, status_code=403)
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(ValueError)
async def invalid_value(request: Request, error: ValueError) -> JSONResponse:
    """Return concise user-correctable errors without stack traces."""
    return JSONResponse({"detail": str(error)}, status_code=400)


def jobs() -> RunManager:
    """Return the application-owned coordinator after startup."""
    if manager is None:
        raise HTTPException(503, "The local coordinator is not ready.")
    return manager


@app.get("/api/app")
def app_info() -> dict[str, Any]:
    """Identify the running application and its input-selection mode."""
    return {"name": "SC_Analyst", "version": __version__, "desktop": os.environ.get("SC_DESKTOP") == "1"}


@app.get("/api/files")
def files(path: str = "") -> dict[str, Any]:
    """Browse read-only local inputs and the public-download virtual folder."""
    directory = input_path(path)
    if not directory.is_dir():
        raise ValueError("Select a directory to browse.")
    local_root = Path(os.environ.get("SC_DATA_ROOT", "data")).resolve()
    public = path.replace("\\", "/") == "public" or path.replace("\\", "/").startswith("public/")
    root = Path(os.environ.get("SC_DOWNLOAD_ROOT", str(local_root / "public"))).resolve() if public else local_root
    prefix = "public/" if public else ""
    entries = [{"name": entry.name, "path": prefix + entry.relative_to(root).as_posix(), "directory": entry.is_dir()} for entry in directory.iterdir() if not entry.name.startswith(".") and entry.resolve().is_relative_to(root) and not (directory == local_root and entry.name == "public")]
    if directory == local_root and Path(os.environ.get("SC_DOWNLOAD_ROOT", str(local_root / "public"))).is_dir():
        entries.append({"name": "public", "path": "public", "directory": True})
    return {"path": "public" if public and directory == root else prefix + directory.relative_to(root).as_posix(), "entries": sorted(entries, key=lambda item: (not item["directory"], item["name"].lower()))}


@app.get("/api/models")
def models() -> dict[str, Any]:
    """Expose installed local model choices and useful connection failures."""
    try:
        return {"models": local_models(), "error": None}
    except Exception as error:
        return {"models": [], "error": f"Local Ollama is unavailable: {error}"}


@app.get("/api/datasets/lookup")
def dataset_lookup(accession: str) -> dict[str, Any]:
    """Find repository records and selectable files for an accession."""
    return dataset_request("/lookup?" + urlencode({"accession": accession}))


@app.get("/api/datasets/downloads")
def dataset_downloads() -> list[dict[str, Any]]:
    """List local public datasets and active transfer progress."""
    return dataset_request("/downloads")


@app.post("/api/datasets/downloads", status_code=201)
def dataset_download(request: DownloadRequest) -> dict[str, Any]:
    """Start preparing user-selected public files in the local data volume."""
    return dataset_request("/downloads", request.model_dump())


@app.get("/api/datasets/downloads/{identifier}")
def dataset_download_status(identifier: str) -> dict[str, Any]:
    """Read one transfer using a constrained identifier."""
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Unknown download.")
    return dataset_request(f"/downloads/{identifier}")


@app.post("/api/datasets/downloads/{identifier}/cancel")
def dataset_download_cancel(identifier: str) -> dict[str, Any]:
    """Cancel a transfer through the isolated dataset service."""
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Unknown download.")
    return dataset_request(f"/downloads/{identifier}/cancel", {})


@app.get("/api/projects")
def list_projects() -> list[dict[str, Any]]:
    """Show one entry per independent dataset."""
    return [project.summary() for project in jobs().projects().values()]


@app.post("/api/projects/{project_id}/rename")
def rename_project(project_id: str, request: RunRename) -> dict[str, Any]:
    """Rename a project independently of its versions."""
    return jobs().rename_project(project_id, request.name)


@app.post("/api/projects/{project_id}/remove")
def remove_project(project_id: str, request: ProjectRemoval) -> dict[str, bool]:
    """Delete a complete project only after explicit confirmation."""
    if not request.confirmed or request.project_id != project_id:
        raise ValueError("Confirm permanent removal of this project first.")
    result = jobs().remove_project(project_id, request.latest_id, request.version_count)
    workspace_metrics.cache_clear()
    return result


@app.get("/api/runs")
def list_runs(summary: bool = False) -> list[dict[str, Any]]:
    """List projects, optionally omitting settings and event history for the sidebar."""
    runs = jobs().list_runs()
    if not summary:
        return runs
    return [{**{key: run.get(key) for key in ("id", "name", "parent_id", "created_at", "updated_at", "status", "completed")}, "request": {
        "input_path": run["request"]["input_path"],
        "inputs": [{"sample_id": source["sample_id"]} for source in run["request"].get("inputs", [])],
    }} for run in runs]


@app.post("/api/runs", status_code=201)
def create_run(request: RunRequest) -> dict[str, Any]:
    """Validate input paths before creating a background QC run."""
    for source in request.inputs or [request]:
        input_path(source.input_path)
        if source.metadata_path:
            input_path(source.metadata_path)
    return jobs().create(request)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    """Return progress and saved scientific summaries for one run."""
    manifest = jobs().get(run_id)
    path = jobs().path(run_id)
    parent = manifest.get("parent_id")
    manifest["parent_available"] = bool(parent and re.fullmatch(r"[a-f0-9]{32}", parent) and (jobs().root / parent / "run.json").is_file())
    for stage in ("metrics", "doublets", "preview"):
        if stage in manifest["completed"]:
            manifest[stage] = read_json(path / stage / "summary.json")
    if "plan" in manifest["completed"]:
        manifest["decision"] = read_json(path / "plan" / "decision.json")
        code = (path / "plan" / "generated_qc.py").read_text(encoding="utf-8")
        manifest["code"] = code
        manifest["resolved_thresholds"] = validate_code(code, list(manifest["metrics"]["samples"]), RunRequest.model_validate(manifest["request"]).thresholds, manifest["metrics"]["mt_genes"] > 0, manifest["request"].get("disabled", []), manifest["request"].get("sample_overrides", {}))
    manifest["artifacts"] = [f"{stage}/{file.name}" for stage in STAGES if stage in manifest["completed"] for file in (path / stage).iterdir() if file.is_file() and not file.name.endswith(".delta.tsv.gz")]
    if manifest.get("snapshot_format") == 1:
        if "preview" in manifest["completed"]:
            manifest["artifacts"].extend(["preview/cells.tsv", "preview/genes.tsv"])
        if "export" in manifest["completed"]:
            manifest["artifacts"].append("export/filtered_counts.h5ad")
    return manifest


@app.get("/api/runs/{run_id}/history")
def project_history(run_id: str) -> list[dict[str, Any]]:
    """List saved QC settings and retention for this project only."""
    return jobs().project_history(run_id)


@app.get("/api/runs/{run_id}/activity")
def run_activity(run_id: str, after: int = Query(default=0, ge=0)) -> dict[str, Any]:
    """Return incremental read-only console history for a validated run."""
    return read_activity(jobs().path(run_id), after)


@app.post("/api/runs/{run_id}/revise", status_code=201)
def revise_run(run_id: str, request: RunRequest) -> dict[str, Any]:
    """Branch an analysis while preserving its parent and compatible checkpoints."""
    parent = jobs().get(run_id)
    if "import" not in parent["completed"] or not jobs().same_inputs(parent["request"], request.model_dump()):
        return create_run(request)
    return jobs().create(request, parent_id=run_id)


@app.post("/api/runs/{run_id}/rename")
def rename_run(run_id: str, request: RunRename) -> dict[str, Any]:
    """Persist a display name separately from immutable analysis settings."""
    return jobs().rename(run_id, request.name)


@app.post("/api/runs/{run_id}/remove")
def remove_run(run_id: str, request: RunRemoval) -> dict[str, bool]:
    """Require explicit confirmation before removing one inactive analysis."""
    if request.run_id != run_id:
        raise ValueError("The removal confirmation does not match the selected run.")
    result = jobs().remove(run_id)
    workspace_metrics.cache_clear()
    return result


@app.post("/api/runs/{run_id}/{action}")
def control_run(run_id: str, action: str) -> dict[str, Any]:
    """Pause, resume or cancel a local QC analysis."""
    return jobs().control(run_id, action)


@app.get("/api/runs/{run_id}/artifacts/{stage}/{name}")
def artifact(run_id: str, stage: str, name: str) -> Response:
    """Download a completed stage artifact without exposing arbitrary files."""
    manifest = jobs().get(run_id)
    if stage not in STAGES or stage not in manifest["completed"] or Path(name).name != name or name.startswith("."):
        raise HTTPException(404, "Artifact not found.")
    path = jobs().path(run_id) / stage / name
    if manifest.get("snapshot_format") == 1:
        if stage == "export" and name == "filtered_counts.h5ad":
            directory = jobs().prepare_matrix(run_id)
            return FileResponse(Path(directory.name) / name, filename=name, media_type="application/octet-stream",
                                background=BackgroundTask(directory.cleanup))
        if stage == "preview" and name in {"cells.tsv", "genes.tsv"}:
            verify_checkpoint(path.parent)
            verify_checkpoint(path.parent.parent / "metrics")

            def rows() -> Iterator[str]:
                """Stream reconstructed table blocks without another copy on disk."""
                for index, frame in enumerate(table_chunks(path)):
                    yield frame.to_csv(index=False, header=index == 0, sep="\t")

            return StreamingResponse(rows(), media_type="text/tab-separated-values",
                                     headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if not path.is_file() or path.is_symlink():
        raise HTTPException(404, "Artifact not found.")
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@app.get("/api/runs/{run_id}/qc")
def qc_report(run_id: str) -> dict[str, Any]:
    """Load saved diagnostics or reconstruct a read-only report for legacy checkpoints."""
    manifest = get_run(run_id)
    if "metrics" not in manifest["completed"]:
        return {"report": None, "run": manifest}
    path = jobs().path(run_id)
    stage = "preview" if "preview" in manifest["completed"] else "metrics"
    report_path = path / stage / "report.json"
    if report_path.exists():
        report = read_json(report_path)
    else:
        cells = read_cells(path / stage / "cells.tsv")
        genes = read_genes(path / stage / "genes.tsv")
        report = build_report(cells, genes, manifest["metrics"]["mt_genes"] > 0)
        report["notes"].append("This report was reconstructed from an older checkpoint. Create a revision for expanded metrics and saved final-matrix diagnostics.")
        if "resolved_thresholds" in manifest:
            report["thresholds"] = threshold_rows(manifest["resolved_thresholds"], manifest["request"], manifest["decision"], cells, manifest["metrics"]["mt_genes"] > 0)
            if "retained" in genes:
                report["thresholds"][-1]["failed_genes"] = int((~genes["retained"].to_numpy(dtype=bool)).sum())
    if "thresholds" not in report and "resolved_thresholds" in manifest:
        report["thresholds"] = threshold_rows(manifest["resolved_thresholds"], manifest["request"], manifest["decision"], mt_available=manifest["metrics"]["mt_genes"] > 0)
    settings = RunRequest.model_validate(manifest["request"])
    if settings.doublets.mode != "off" and "doublets" in manifest["completed"]:
        doublet_cells, report["doublets"] = attach_doublets(path, read_cells(path / "metrics" / "cells.tsv"), settings.doublets)
        for sample, frame in doublet_cells.groupby("sample", sort=False):
            sample_report = report["samples"][sample]
            sample_report["doublet_groups"] = sorted(frame["doublet_group"].unique().tolist())
            sample_report["unassessed_cells"] = int(frame["doublet_status"].ne("called").sum())
    return {"report": report, "run": manifest}


@app.post("/api/runs/{run_id}/qc/advice")
def qc_advice(run_id: str, request: AdviceRequest) -> dict[str, Any]:
    """Supply read-only measured context to optional chat without entering the run coordinator."""
    snapshot = qc_report(run_id)
    report = snapshot["report"]
    manifest = snapshot["run"]
    if report is None:
        raise ValueError("Calculate QC metrics before asking about this run.")
    if request.sample not in report["samples"]:
        raise ValueError("Select a sample present in the saved QC report.")
    context = {"checkpoint": "preview" if report["filtered"] else "metrics", "run_status": manifest["status"], "sample": request.sample, "dataset_context": manifest["request"].get("dataset_context", {}), "sample_metrics": deepcopy(report["samples"][request.sample]), "totals_all_samples": report["totals"], "metric_availability": report.get("metric_availability", {}), "thresholds": [row for row in report.get("thresholds", []) if row["sample"] in {request.sample, "All retained cells"}], "warnings": manifest["metrics"].get("warnings", []) + report.get("flags", []), "limitations": report["notes"]}
    context["selected_settings"] = {key: manifest["request"].get(key) for key in ("thresholds", "adaptive", "mad_multiplier", "mad_transform", "mad_scope", "sample_overrides", "doublets")}
    if report.get("doublets", {}).get("mode", "off") != "off":
        doublets = report["doublets"]
        context["doublet_coverage_all_libraries"] = {"mode": doublets["mode"], "batch_key": doublets["batch_key"], "expected_rate": doublets["expected_rate"],
            **{key: sum(group[key] for group in doublets["groups"].values()) for key in ("input_cells", "scored_cells", "predicted_doublets", "unassessed_cells")},
            "basis": "Global library coverage, not selected-sample totals. Per-library thresholds, distributions and warnings are in the doublet report."}
    context["available_methods"] = "Off, explicit Value, or median +/- multiplier times unscaled MAD. Shared adaptive rules use per-sample medians and MADs unless pooled (all input cells, cell-weighted). Adaptive exceptions always use the individual sample. Counts/genes optionally use log1p and back-transformation; mitochondrial percentage is untransformed. Bounds are inclusive, gene bounds round outward, and zero MAD leaves the bound unset. Gene prevalence uses retained cells."
    for metric in context["sample_metrics"]["metrics"].values():
        for phase in ("before", "after"):
            if metric.get(phase):
                metric[phase] = {key: value for key, value in metric[phase].items() if key != "histogram"}
    try:
        return ask_adviser(request, context)
    except OSError as error:
        raise HTTPException(503, "Local advice is unavailable. QC results and controls remain available.") from error


@app.get("/api/runs/{run_id}/qc/genes")
def qc_genes(run_id: str, query: str = Query(default="", max_length=200), limit: int = Query(default=12, ge=1, le=50)) -> dict[str, Any]:
    """Search saved features or suggest abundant genes without running new analysis."""
    manifest = jobs().get(run_id)
    if "metrics" not in manifest["completed"]:
        raise ValueError("Calculate QC metrics before exploring genes.")
    return {"genes": find_genes(jobs().path(run_id), query, limit), "basis": "Global input counts; matching symbols remain separate gene IDs."}


@app.post("/api/runs/{run_id}/qc/workspace")
def qc_workspace(run_id: str, request: WorkspaceRequest) -> dict[str, Any]:
    """Explore draft rules and exact selections without modifying a saved run."""
    if "metrics" not in jobs().get(run_id)["completed"]:
        raise ValueError("Calculate QC metrics before opening the cell workspace.")
    return workspace_view(jobs().path(run_id), request)


@app.get("/api/runs/{run_id}/qc/samples")
def qc_samples(run_id: str, group_by: str = "", sample: str = "") -> dict[str, Any]:
    """Compare exact saved sample and metadata retention without changing analysis settings."""
    if "metrics" not in jobs().get(run_id)["completed"]:
        raise ValueError("Calculate QC metrics before comparing samples.")
    return sample_comparison(jobs().path(run_id), group_by, sample)


@app.get("/api/runs/{run_id}/qc/gene")
def qc_gene(run_id: str, gene_id: str, sample: str, state: str = "all") -> dict[str, Any]:
    """Return exact selected-gene summaries and binned views from immutable counts."""
    manifest = jobs().get(run_id)
    if "metrics" not in manifest["completed"]:
        raise ValueError("Calculate QC metrics before exploring genes.")
    stage = "preview" if "preview" in manifest["completed"] else "metrics"
    return gene_profile(jobs().path(run_id), sample, gene_id, stage, state)


@app.get("/api/runs/{run_id}/qc/table")
def qc_table(run_id: str, kind: str = "cells", state: str = "all", sample: str = "", reason: str = "", query: str = "", offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Page through exact QC records with literal filtering and bounded response sizes."""
    manifest = jobs().get(run_id)
    if kind not in {"cells", "genes"} or state not in {"all", "retained", "removed"}:
        raise ValueError("Choose cells or genes and a valid retention filter.")
    stage = "preview" if "preview" in manifest["completed"] else "metrics"
    if stage not in manifest["completed"]:
        raise ValueError("QC metrics are not ready yet.")
    if state != "all" and stage != "preview":
        raise ValueError("Retention filters are available after the filtering preview.")
    path = jobs().path(run_id) / stage / (kind + ".tsv")
    records: list[dict[str, str]] = []
    skipped = 0
    columns: list[str] = []
    with closing(table_chunks(path)) as reader:
        for frame in reader:
            columns = list(frame.columns)
            if state != "all":
                frame = frame[frame["retained"].eq("True" if state == "retained" else "False")]
            if sample and "sample" in frame:
                frame = frame[frame["sample"].eq(sample)]
            if reason and "exclusion_reason" in frame:
                frame = frame[frame["exclusion_reason"].str.contains(r"(?:^|;)" + re.escape(reason) + r"(?:;|$)", regex=True)]
            if query:
                match = pd.Series(False, index=frame.index)
                for column in ("cell_id", "gene_id", "gene_symbols", "sample", "gene_group"):
                    if column in frame:
                        match |= frame[column].str.contains(query, case=False, regex=False)
                frame = frame[match]
            if skipped + len(frame) <= offset:
                skipped += len(frame)
                continue
            start = max(0, offset - skipped)
            records.extend(frame.iloc[start:start + limit + 1 - len(records)].to_dict(orient="records"))
            skipped += len(frame)
            if len(records) > limit:
                break
    return {"columns": columns, "rows": records[:limit], "offset": offset, "has_more": len(records) > limit, "stage": stage}


@app.get("/")
def index() -> FileResponse:
    """Open the local QC workbench."""
    return FileResponse(STATIC / "index.html")


@app.get("/qc/{run_id}")
def qc_page(run_id: str) -> Response:
    """Open completed QC rules or return unfinished runs to their progress page."""
    if "plan" not in jobs().get(run_id)["completed"]:
        return RedirectResponse(f"/?run={run_id}", status_code=303)
    return FileResponse(STATIC / "qc.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
