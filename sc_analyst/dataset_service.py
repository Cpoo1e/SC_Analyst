"""Expose public dataset discovery in a separate network-enabled container."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from sc_analyst.contracts import DownloadRequest
from sc_analyst.datasets import DatasetDownloads

downloads: DatasetDownloads | None = None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Own one durable local downloader for the service lifetime."""
    global downloads
    downloads = DatasetDownloads(Path(os.environ.get("SC_DOWNLOAD_ROOT", "data/public")))
    try:
        yield
    finally:
        downloads.shutdown()
        downloads = None


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


def coordinator() -> DatasetDownloads:
    """Return the started download coordinator."""
    if downloads is None:
        raise ValueError("The dataset download service is not ready.")
    return downloads


@app.exception_handler(ValueError)
async def invalid_value(request: Request, error: ValueError) -> JSONResponse:
    """Return concise actionable lookup or transfer errors."""
    return JSONResponse({"detail": str(error)}, status_code=400)


@app.get("/lookup")
def lookup(accession: str) -> dict[str, Any]:
    """Resolve an accession through supported public repositories."""
    return coordinator().lookup(accession)


@app.get("/downloads")
def list_downloads() -> list[dict[str, Any]]:
    """Restore transfer progress and previously prepared datasets."""
    return coordinator().list_downloads()


@app.post("/downloads", status_code=201)
def start_download(request: DownloadRequest) -> dict[str, Any]:
    """Start downloading only the files explicitly selected by the user."""
    return coordinator().start(request.catalog_id, request.file_ids)


@app.get("/downloads/{identifier}")
def get_download(identifier: str) -> dict[str, Any]:
    """Return durable transfer progress and prepared matrix options."""
    return coordinator().get(identifier)


@app.post("/downloads/{identifier}/cancel")
def cancel_download(identifier: str) -> dict[str, Any]:
    """Cancel an in-flight transfer without touching existing QC analyses."""
    return coordinator().cancel(identifier)
