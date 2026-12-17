"""Resolve public accessions and prepare selected count files on this computer."""

import gzip
import hashlib
import json
import os
import re
import shutil
import tarfile
import threading
import time
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from sc_analyst import __version__

HOSTS = {"www.ncbi.nlm.nih.gov", "ftp.ncbi.nlm.nih.gov", "www.ebi.ac.uk", "ftp.ebi.ac.uk"}
DISK_RESERVE = 1024**3
MAX_EXTRACTED_BYTES = 64 * 1024**3
MAX_MEMBERS = 100_000
MAX_DEPTH = 4
ACCESSION = re.compile(r"(?:GSE|GSM)[1-9]\d*|(?:E-[A-Z]+-|S-[A-Z]+)[1-9]\d*")


class AccessionNotFound(ValueError):
    """Identify a missing public record separately from repository failures."""


def public_url(url: str) -> str:
    """Restrict repository requests and every redirect to known HTTPS hosts."""
    if url.startswith("ftp://"):
        url = "https://" + url[6:]
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS or parts.port not in (None, 443) or parts.username or parts.password:
        raise ValueError("This file is hosted outside the supported public repositories.")
    return url


class RepositoryRedirect(HTTPRedirectHandler):
    """Apply the repository allowlist before following HTTP redirects."""

    def redirect_request(self, req: Request, fp: BinaryIO, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        """Reject redirects to arbitrary hosts or insecure destinations."""
        return super().redirect_request(req, fp, code, msg, headers, public_url(newurl))


def open_public(url: str) -> Any:
    """Open a supported repository with a finite connection/read timeout."""
    return build_opener(RepositoryRedirect()).open(Request(public_url(url), headers={"User-Agent": f"SC_Analyst/{__version__} accession-loader"}), timeout=45)


def remote_text(url: str) -> str:
    """Read bounded accession metadata rather than count matrices into memory."""
    with open_public(url) as response:
        body = response.read(32 * 1024 * 1024 + 1)
    if len(body) > 32 * 1024 * 1024:
        raise ValueError("The repository metadata response is too large; open a sample accession instead.")
    return body.decode("utf-8-sig")


def file_record(url: str, name: str, size: int | None = None, description: str = "") -> dict[str, Any]:
    """Describe a remote file without asserting that its contents are raw counts."""
    url = public_url(url)
    lower = name.lower()
    if re.search(r"\.(fastq|fq|bam|cram|sra)(\.gz)?$", lower):
        kind = "Sequencing reads — not a count matrix"
        selectable = False
    elif lower.endswith((".tar", ".tar.gz", ".tgz", ".zip")):
        kind, selectable = "Archive — contents checked after download", True
    elif re.search(r"\.(h5ad|h5|hdf5|mtx|csv|tsv|txt)(\.gz)?$", lower):
        kind, selectable = "Matrix, companion file or metadata — review contents", True
    else:
        kind, selectable = "Other file — not supported for import", False
    if re.search(r"rpkm|fpkm|tpm|normaliz|scaled|logcounts", lower + " " + description.lower()):
        kind += "; may contain normalized expression"
    return {"id": hashlib.sha256(url.encode()).hexdigest()[:24], "name": name, "url": url, "size": size, "description": description, "kind": kind, "selectable": selectable}


def geo_study(accession: str) -> dict[str, Any]:
    """Read GEO record metadata and supplementary file URLs without expression tables."""
    url = "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?" + urlencode({"acc": accession, "targ": "self", "form": "text", "view": "full"})
    body = remote_text(url)
    if not re.search(r"\^(?:SERIES|SAMPLE)\s*=\s*" + re.escape(accession) + r"\b", body):
        raise AccessionNotFound("No public GEO record was returned for this accession.")
    fields: dict[str, list[str]] = {}
    for line in body.splitlines():
        if line.startswith("!") and " = " in line:
            key, value = line[1:].split(" = ", 1)
            fields.setdefault(key, []).append(value.strip())
    prefix = "Series" if accession.startswith("GSE") else "Sample"
    files = {}
    warnings = []
    for key, values in fields.items():
        if key.startswith(prefix + "_supplementary_file"):
            for value in values:
                if value.upper() == "NONE":
                    continue
                try:
                    item = file_record(value, unquote(PurePosixPath(urlsplit(value).path).name))
                    files[item["id"]] = item
                except ValueError:
                    warnings.append("A supplementary file uses an unsupported external host; see the source record.")
    related = fields.get("Series_sample_id", []) + fields.get("Sample_series_id", [])
    for relation in fields.get(prefix + "_relation", []):
        related.extend(re.findall(r"\bGSE\d+\b", relation))
    return {"source": "NCBI GEO", "accession": accession, "title": " ".join(fields.get(prefix + "_title", [accession])), "url": f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={accession}", "organism": "; ".join(fields.get("Sample_organism_ch1", [])), "description": "\n".join(fields.get(prefix + "_summary", [])), "files": list(files.values()), "related": list(dict.fromkeys(item for item in related if item != accession)), "warnings": sorted(set(warnings))}


def biostudies_study(accession: str) -> dict[str, Any]:
    """Read ArrayExpress/BioStudies metadata and nested official file entries."""
    base = f"https://www.ebi.ac.uk/biostudies/api/v1/studies/{accession}"
    data = json.loads(remote_text(base))
    if data.get("accno", "").upper() != accession:
        raise AccessionNotFound("No matching public BioStudies record was returned.")
    info = json.loads(remote_text(base + "/info"))
    root = public_url(info["httpLink"]).rstrip("/") + "/Files/"
    attributes: dict[str, list[str]] = {}
    files: dict[str, dict[str, Any]] = {}
    related: set[str] = set()
    pending = [data]
    while pending:
        node = pending.pop()
        if isinstance(node, list):
            pending.extend(node)
        elif isinstance(node, dict):
            if node.get("type") == "file" and node.get("path"):
                name = node["path"]
                description = "; ".join(str(attr.get("value", "")) for attr in node.get("attributes", []))
                item = file_record(root + quote(name, safe="/"), name, node.get("size"), description)
                files[item["id"]] = item
            for attr in node.get("attributes", []):
                if isinstance(attr, dict):
                    attributes.setdefault(attr.get("name", "").lower(), []).append(str(attr.get("value", "")))
            if "url" in node:
                related.update(re.findall(r"\b(?:GSE\d+|E-[A-Z]+-\d+|S-[A-Z]+\d+)\b", str(node["url"])))
            pending.extend(value for key, value in node.items() if key not in {"attributes", "valqual"} and isinstance(value, (dict, list)))
    return {"source": "EMBL-EBI BioStudies / ArrayExpress", "accession": accession, "title": attributes.get("title", [accession])[0], "url": f"https://www.ebi.ac.uk/biostudies/studies/{accession}", "organism": "; ".join(sorted(set(attributes.get("organism", [])))), "description": "\n".join(attributes.get("description", [])[:1]), "files": list(files.values()), "related": sorted(related - {accession}), "warnings": []}


def lookup_accession(value: str) -> dict[str, Any]:
    """Resolve an exact accession and its known GEO/ArrayExpress counterpart."""
    accession = value.strip().upper()
    if not ACCESSION.fullmatch(accession):
        raise ValueError("Enter a GEO GSE/GSM or BioStudies/ArrayExpress accession such as E-MTAB-5061 or S-BSST123. Raw-read SRA/ENA accessions are not count-matrix records.")
    queries = []
    if accession.startswith(("GSE", "GSM")):
        queries.append(("NCBI GEO", accession, geo_study))
        if accession.startswith("GSE"):
            queries.append(("BioStudies / ArrayExpress", "E-GEOD-" + accession[3:], biostudies_study))
    else:
        queries.append(("BioStudies / ArrayExpress", accession, biostudies_study))
        if accession.startswith("E-GEOD-"):
            queries.append(("NCBI GEO", "GSE" + accession[7:], geo_study))
    studies, checked = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [(source, identifier, pool.submit(resolver, identifier)) for source, identifier, resolver in queries]
        for source, identifier, future in futures:
            try:
                studies.append(future.result())
                checked.append({"source": source, "accession": identifier, "status": "Found"})
            except HTTPError as error:
                error.close()
                checked.append({"source": source, "accession": identifier, "status": "Not found" if error.code in {400, 404} else f"Repository unavailable (HTTP {error.code})"})
            except AccessionNotFound:
                checked.append({"source": source, "accession": identifier, "status": "Not found"})
            except (URLError, TimeoutError, OSError, ValueError, KeyError) as error:
                checked.append({"source": source, "accession": identifier, "status": f"Lookup failed: {str(error)[:220]}"})
    return {"accession": accession, "studies": studies, "checked": checked}


def safe_member(root: Path, name: str) -> Path:
    """Confine archive members to their destination on Windows and Linux."""
    parts = PurePosixPath(name).parts
    if (not name or "\\" in name or ":" in name or "\x00" in name or PurePosixPath(name).is_absolute()
            or ".." in parts or len(parts) > 64 or any(part.endswith((" ", ".")) for part in parts)):
        raise ValueError("Archive contains an unsafe file path.")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Archive contains an unsafe file path.")
    return path


def require_space(directory: Path, size: int) -> None:
    """Keep space for the operating system and the transfer manifest."""
    if size < 0 or shutil.disk_usage(directory).free < size + DISK_RESERVE:
        raise ValueError("Insufficient disk space. Downloads must leave at least 1 GiB free.")


class ExtractionBudget:
    """Count declared members and actual expanded bytes across an entire download."""

    def __init__(self) -> None:
        """Start with one shared allowance for all nested archives."""
        self.members = 0
        self.remaining = MAX_EXTRACTED_BYTES

    def member(self, directory: Path, size: int, cancelled: threading.Event) -> None:
        """Reject oversized entries and stop even when archives contain only directories."""
        if cancelled.is_set():
            raise InterruptedError("Download cancelled.")
        self.members += 1
        if self.members > MAX_MEMBERS:
            raise ValueError("Too many archive entries. Select fewer files or import locally.")
        if size > self.remaining:
            raise ValueError("Extraction exceeds 64 GiB. Select fewer files or import locally.")
        require_space(directory, size)


def copy_stream(source: BinaryIO, target: Path, cancelled: threading.Event, budget: ExtractionBudget) -> None:
    """Charge expanded bytes before writing, including streams without known sizes."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError("Archive contains duplicate or conflicting file paths.")
    partial = target.with_name(target.name + ".part")
    try:
        with partial.open("xb") as handle:
            while True:
                if cancelled.is_set():
                    raise InterruptedError("Download cancelled.")
                block = source.read(1024 * 1024)
                if not block:
                    break
                if len(block) > budget.remaining:
                    raise ValueError("Extraction exceeds 64 GiB. Select fewer files or import locally.")
                require_space(target.parent, len(block))
                budget.remaining -= len(block)
                handle.write(block)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def unpack(source: Path, destination: Path, cancelled: threading.Event, budget: ExtractionBudget | None = None) -> list[Path]:
    """Unpack archives without links, traversal, special files or overwrites."""
    budget = budget or ExtractionBudget()
    destination.mkdir(parents=True)
    extracted = []
    if source.name.lower().endswith(".zip"):
        with zipfile.ZipFile(source) as archive:
            for item in archive.infolist():
                budget.member(destination, item.file_size, cancelled)
                target = safe_member(destination, item.filename)
                mode = item.external_attr >> 16
                if (mode & 0o170000) not in (0, 0o100000, 0o040000):
                    raise ValueError("Archive contains a link or special file.")
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    with archive.open(item) as handle:
                        copy_stream(handle, target, cancelled, budget)
                    extracted.append(target)
    else:
        with tarfile.open(source, "r|*") as archive:
            for item in archive:
                budget.member(destination, item.size, cancelled)
                target = safe_member(destination, item.name)
                if item.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif item.isfile():
                    with archive.extractfile(item) as handle:
                        copy_stream(handle, target, cancelled, budget)
                    extracted.append(target)
                else:
                    raise ValueError("Archive contains a link or special file.")
    return extracted


def prepare_downloads(folder: Path, downloaded: list[Path], cancelled: threading.Event) -> dict[str, Any]:
    """Find supported matrices and pair exact matching 10x companion prefixes."""
    pending = deque((path, 0) for path in downloaded)
    files: list[Path] = []
    budget = ExtractionBudget()
    archive_number = 0
    while pending:
        if cancelled.is_set():
            raise InterruptedError("Download cancelled.")
        path, depth = pending.popleft()
        lower = path.name.lower()
        if lower.endswith((".tar", ".tar.gz", ".tgz", ".zip")):
            if depth >= MAX_DEPTH:
                raise ValueError("Archive nesting exceeds four levels. Extract trusted files locally.")
            archive_number += 1
            members = unpack(path, folder / "unpacked" / str(archive_number), cancelled, budget)
            pending.extend((member, depth + 1) for member in members)
        elif lower.endswith(".gz") and not lower.endswith(".mtx.gz"):
            budget.member(folder, 0, cancelled)
            target = path.with_suffix("")
            with gzip.open(path, "rb") as handle:
                copy_stream(handle, target, cancelled, budget)
            files.append(target)
        else:
            files.append(path)
    candidates, metadata, warnings = [], [], []
    directories: dict[Path, dict[str, list[Path]]] = {}
    for file in files:
        directories.setdefault(file.parent, {}).setdefault(file.name.lower(), []).append(file)
    companions: set[Path] = set()
    files.sort()
    for matrix in files:
        match = re.fullmatch(r"(.*)matrix\.mtx(\.gz)?", matrix.name, re.IGNORECASE)
        if not match:
            continue
        prefix = match[1]
        nearby = directories[matrix.parent]
        barcodes = [file for suffix in (".gz", "") for file in nearby.get((prefix + "barcodes.tsv" + suffix).lower(), [])]
        features = [file for suffix in (".gz", "") for file in nearby.get((prefix + "features.tsv" + suffix).lower(), [])]
        if not features:
            features = [file for suffix in (".gz", "") for file in nearby.get((prefix + "genes.tsv" + suffix).lower(), [])]
        if len(barcodes) != 1 or len(features) != 1:
            warnings.append(f"{matrix.name}: missing matching or ambiguous barcodes/features; no matrix was guessed.")
            continue
        barcode, feature = barcodes[0], features[0]
        target = folder / "matrices" / str(len(candidates) + 1)
        target.mkdir(parents=True)
        for source, stem in ((matrix, "matrix.mtx"), (barcode, "barcodes.tsv"), (feature, "features.tsv")):
            os.link(source, target / (stem + (".gz" if source.suffix.lower() == ".gz" else "")))
        companions.update((matrix, barcode, feature))
        candidates.append({"path": target.relative_to(folder).as_posix(), "name": prefix.rstrip("_-. ") or matrix.parent.name, "format": "10x MTX", "note": "Matrix and exact matching barcode/feature files."})
    for path in files:
        if path in companions:
            continue
        lower = path.name.lower()
        if lower.endswith((".h5ad", ".h5", ".hdf5")):
            candidates.append({"path": path.relative_to(folder).as_posix(), "name": path.name, "format": "AnnData" if lower.endswith(".h5ad") else "10x HDF5", "note": "Confirm raw counts and choose a counts layer if needed; normalized X is not suitable."})
        elif lower.endswith((".csv", ".tsv")) and not re.search(r"(?:barcodes|features|genes)\.tsv$", lower):
            metadata.append({"path": path.relative_to(folder).as_posix(), "name": path.name})
            candidates.append({"path": path.relative_to(folder).as_posix(), "name": path.name, "format": "Table candidate", "note": "Must be raw counts with cells in rows, genes in columns and cell IDs in the first column. Metadata is not a count matrix."})
    if not candidates:
        warnings.append("No directly supported matrix was found. This study may provide reads, normalized expression, incomplete MTX files or custom text formats. See the source record; no QC run was started.")
    return {"candidates": candidates, "metadata": metadata, "warnings": warnings}


class DatasetDownloads:
    """Persist accession catalogs and one cancellable local download at a time."""

    def __init__(self, root: Path) -> None:
        """Recover saved downloads and mark interrupted transfers for retry."""
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        (root / ".catalogs").mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.cancelled: dict[str, threading.Event] = {}
        for path in self.root.glob("*/download.json"):
            state = json.loads(path.read_text(encoding="utf-8"))
            if state["status"] in {"queued", "downloading", "preparing", "cancelling"}:
                state.update(status="interrupted", error="The download service restarted. Retry the download; completed imports remain available.")
                self.save(state)

    def save(self, state: dict[str, Any]) -> None:
        """Atomically publish a download manifest to polling readers."""
        path = self.root / state["id"] / "download.json"
        temporary = path.with_suffix(".tmp")
        with self.lock:
            temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)

    def lookup(self, accession: str) -> dict[str, Any]:
        """Save server-owned file choices so clients never submit download URLs."""
        catalog = lookup_accession(accession)
        catalog["id"] = uuid4().hex
        catalog["looked_up_at"] = datetime.now(timezone.utc).isoformat()
        (self.root / ".catalogs" / (catalog["id"] + ".json")).write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
        return catalog

    def get(self, identifier: str) -> dict[str, Any]:
        """Read a saved download without accepting filesystem paths."""
        if not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise ValueError("Unknown download.")
        path = self.root / identifier / "download.json"
        with self.lock:
            if not path.is_file():
                raise ValueError("Unknown download.")
            return json.loads(path.read_text(encoding="utf-8"))

    def list_downloads(self) -> list[dict[str, Any]]:
        """List durable transfer states, including reusable prepared matrices."""
        return sorted((self.get(path.parent.name) for path in self.root.glob("*/download.json")), key=lambda state: state["created_at"], reverse=True)

    def start(self, catalog_id: str, file_ids: list[str]) -> dict[str, Any]:
        """Validate selected catalog entries and schedule their local preparation."""
        if not re.fullmatch(r"[a-f0-9]{32}", catalog_id) or not file_ids or len(file_ids) != len(set(file_ids)):
            raise ValueError("Select one or more distinct files from a lookup result.")
        path = self.root / ".catalogs" / (catalog_id + ".json")
        if not path.is_file():
            raise ValueError("Look up the accession again before downloading.")
        catalog = json.loads(path.read_text(encoding="utf-8"))
        available = {item["id"]: item for study in catalog["studies"] for item in study["files"]}
        if any(identifier not in available or not available[identifier]["selectable"] for identifier in file_ids):
            raise ValueError("A selected file is unavailable or unsupported.")
        with self.lock:
            if any(state["status"] in {"queued", "downloading", "preparing", "cancelling"} for state in self.list_downloads()):
                raise ValueError("A download is already active. Wait for it or cancel it first.")
            identifier = uuid4().hex
            (self.root / identifier).mkdir()
            state = {"id": identifier, "accession": catalog["accession"], "created_at": datetime.now(timezone.utc).isoformat(), "status": "queued", "files": [dict(available[key], downloaded_bytes=0) for key in file_ids], "current_file": None, "error": None, "candidates": [], "metadata": [], "warnings": [], "source": catalog}
            self.cancelled[identifier] = threading.Event()
            self.save(state)
            self.pool.submit(self.run, state)
        return self.get(identifier)

    def cancel(self, identifier: str) -> dict[str, Any]:
        """Request cancellation without deleting completed downloads or analyses."""
        state = self.get(identifier)
        event = self.cancelled.get(identifier)
        if event and state["status"] in {"queued", "downloading", "preparing"}:
            event.set()
        return self.get(identifier)

    def run(self, state: dict[str, Any]) -> None:
        """Download chosen files, verify transfer lengths and prepare matrix choices."""
        cancelled = self.cancelled[state["id"]]
        folder = self.root / state["id"]
        downloaded = []
        try:
            require_space(folder, sum(int(item["size"] or 0) for item in state["files"]))
            state["status"] = "downloading"
            for index, item in enumerate(state["files"]):
                if cancelled.is_set():
                    raise InterruptedError("Download cancelled.")
                state["current_file"] = item["name"]
                self.save(state)
                name = PurePosixPath(item["name"]).name
                target = safe_member(folder / "files", name)
                if target in downloaded:
                    target = folder / "files" / str(index) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                last_update = time.monotonic()
                with open_public(item["url"]) as response, target.with_name(target.name + ".part").open("xb") as handle:
                    if "text/html" in response.headers.get("Content-Type", "").lower():
                        raise ValueError("The repository returned a web page instead of the selected file.")
                    size = response.headers.get("Content-Length") or item["size"]
                    expected = int(size) if size is not None else None
                    require_space(folder, expected or 0)
                    item["size"] = expected
                    while True:
                        if cancelled.is_set():
                            raise InterruptedError("Download cancelled.")
                        block = response.read(1024 * 1024)
                        if not block:
                            break
                        if expected is not None and item["downloaded_bytes"] + len(block) > expected:
                            raise ValueError("The transfer exceeded its declared size.")
                        require_space(folder, len(block))
                        handle.write(block)
                        digest.update(block)
                        item["downloaded_bytes"] += len(block)
                        if time.monotonic() - last_update >= 1:
                            self.save(state)
                            last_update = time.monotonic()
                if expected is not None and item["downloaded_bytes"] != expected:
                    raise ValueError("The transfer ended before the complete file arrived. Retry the download.")
                target.with_name(target.name + ".part").replace(target)
                item.update(sha256=digest.hexdigest(), local_path=target.relative_to(folder).as_posix())
                downloaded.append(target)
            state.update(status="preparing", current_file=None)
            self.save(state)
            state.update(prepare_downloads(folder, downloaded, cancelled))
            if cancelled.is_set():
                raise InterruptedError("Download cancelled.")
            for item in state["candidates"] + state["metadata"]:
                item["path"] = "public/" + state["id"] + "/" + item["path"]
            state["status"] = "ready"
        except InterruptedError:
            state.update(status="cancelled", error="Download cancelled. No QC run was started.")
        except Exception as error:
            state.update(status="failed", error=f"Download could not be prepared: {str(error)[:350]}")
        finally:
            if state["status"] != "ready":
                state.update(candidates=[], metadata=[])
                for name in ("files", "matrices", "unpacked"):
                    directory = folder / name
                    if directory.is_dir() and not directory.is_symlink() and not directory.is_junction():
                        try:
                            shutil.rmtree(directory)
                        except OSError:
                            state["error"] += " Some temporary files could not be removed."
            self.save(state)
            self.cancelled.pop(state["id"], None)

    def shutdown(self) -> None:
        """Cancel active work before stopping the local service."""
        for event in list(self.cancelled.values()):
            event.set()
        self.pool.shutdown(wait=True)
