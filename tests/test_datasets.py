"""Public accession resolution, safe preparation and durable local import checks."""

import gzip
import hashlib
import io
import json
import tarfile
import tempfile
import threading
import time
import unittest
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from socket import socket
from typing import Any
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import uvicorn
from fastapi import FastAPI
from pydantic import ValidationError

from sc_analyst.api import dataset_download_cancel, dataset_download_status, dataset_lookup
from sc_analyst.api import app as qc_app
from sc_analyst.contracts import DownloadRequest, RunRequest
from sc_analyst.dataset_client import dataset_request
from sc_analyst.datasets import DatasetDownloads, RepositoryRedirect, biostudies_study, file_record, geo_study, lookup_accession, prepare_downloads, public_url, safe_member, unpack
from sc_analyst.dataset_service import app as download_app
from sc_analyst.science import prepare_counts
from sc_analyst.storage import read_json, write_json
from sc_analyst.worker import run_stage


class RepositoryResponse(io.BytesIO):
    """Supply exact transfer bytes and headers without contacting repositories."""

    def __init__(self, body: bytes, length: int | None = None, content_type: str = "application/octet-stream") -> None:
        """Create a context-managed response with a known advertised length."""
        super().__init__(body)
        self.headers = {"Content-Length": str(len(body) if length is None else length), "Content-Type": content_type}


def finished(manager: DatasetDownloads, identifier: str) -> dict[str, Any]:
    """Wait briefly for an isolated test transfer to reach a terminal state."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = manager.get(identifier)
        if state["status"] not in {"queued", "downloading", "preparing"}:
            return state
        time.sleep(0.01)
    raise AssertionError("Test download did not finish.")


def catalog(file: dict[str, Any]) -> dict[str, Any]:
    """Make one minimal resolved study with a real file identifier."""
    return {"accession": "GSE123", "studies": [{"accession": "GSE123", "title": "Test study", "url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123", "files": [file]}], "checked": []}


@contextmanager
def test_server(app: FastAPI) -> Iterator[str]:
    """Run the real HTTP routes on an ephemeral loopback port during a test."""
    listener = socket()
    listener.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, log_level="critical", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not server.started:
            raise AssertionError("The test HTTP service did not start.")
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()


class AccessionTests(unittest.TestCase):
    """Keep accessions, repository outcomes and files linked without guessing."""

    def test_geo_self_record_retains_numbered_files_and_sample_choices(self) -> None:
        """Read official SOFT metadata without requesting every sample or expression table."""
        soft = "^SERIES = GSE123\n!Series_title = A study\n!Series_sample_id = GSM4\n!Series_supplementary_file = ftp://ftp.ncbi.nlm.nih.gov/geo/series/GSEnnn/GSE123/suppl/counts.tar\n!Series_supplementary_file_1 = https://unknown.example/matrix.h5ad\n!Series_supplementary_file_2 = NONE\n"
        with patch("sc_analyst.datasets.remote_text", return_value=soft) as read:
            study = geo_study("GSE123")
        self.assertEqual(study["related"], ["GSM4"])
        self.assertEqual(study["files"][0]["url"].split(":")[0], "https")
        self.assertEqual(len(study["files"]), 1)
        self.assertTrue(study["warnings"])
        self.assertIn("targ=self", read.call_args.args[0])
        read.assert_called_once()
        with patch("sc_analyst.datasets.remote_text", return_value="No items found"):
            missing = lookup_accession("GSM999")
        self.assertEqual(missing["checked"][0]["status"], "Not found")

    def test_biostudies_nested_files_use_canonical_file_root(self) -> None:
        """Preserve paths, sizes, organism and normalized-data warnings from PageTab JSON."""
        data = {"accno": "E-MTAB-123", "attributes": [{"name": "Title", "value": "Study title"}], "section": {"attributes": [{"name": "Organism", "value": "Homo sapiens"}], "subsections": [[{"files": [[{"type": "file", "path": "folder/a counts.tsv.gz", "size": 42, "attributes": [{"name": "Description", "value": "TPM normalized"}]}]]}]], "links": [[{"url": "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123"}]]}}
        with patch("sc_analyst.datasets.remote_text", side_effect=[json.dumps(data), json.dumps({"httpLink": "https://ftp.ebi.ac.uk/biostudies/fire/E-MTAB-/123/E-MTAB-123"})]):
            study = biostudies_study("E-MTAB-123")
        item = study["files"][0]
        self.assertTrue(item["url"].endswith("/Files/folder/a%20counts.tsv.gz"))
        self.assertEqual(item["size"], 42)
        self.assertIn("normalized", item["kind"])
        self.assertEqual(study["organism"], "Homo sapiens")
        self.assertEqual(study["related"], ["GSE123"])

    def test_lookup_preserves_partial_repository_failure(self) -> None:
        """Return successful counterparts and a clear failed-source status together."""
        with patch("sc_analyst.datasets.geo_study", side_effect=URLError("offline")), patch("sc_analyst.datasets.biostudies_study", return_value={"accession": "E-GEOD-123"}) as bio:
            result = lookup_accession(" gse123 ")
        bio.assert_called_once_with("E-GEOD-123")
        self.assertEqual(len(result["studies"]), 1)
        self.assertIn("Lookup failed", result["checked"][0]["status"])
        with patch("sc_analyst.datasets.geo_study", side_effect=HTTPError("url", 404, "missing", {}, None)), patch("sc_analyst.datasets.biostudies_study", side_effect=ValueError("No record")):
            result = lookup_accession("GSE123")
        self.assertEqual(result["studies"], [])
        self.assertEqual(result["checked"][0]["status"], "Not found")

    def test_invalid_accessions_and_raw_reads_do_not_become_matrices(self) -> None:
        """Reject URLs/read accessions and classify reads independently of count files."""
        for value in ("", "https://example.org/GSE123", "GSE123/../a", "SRR123", "GSE0"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                lookup_accession(value)
        self.assertFalse(file_record("https://ftp.ncbi.nlm.nih.gov/a.fastq.gz", "a.fastq.gz")["selectable"])
        self.assertTrue(file_record("https://ftp.ncbi.nlm.nih.gov/a.tar", "a.tar")["selectable"])
        with patch("sc_analyst.datasets.biostudies_study", return_value={"accession": "S-BSST717"}) as bio:
            lookup_accession("S-BSST717")
        bio.assert_called_once_with("S-BSST717")

    def test_url_and_redirect_allowlists(self) -> None:
        """Block arbitrary, credentialed, insecure and lookalike destinations before opening."""
        for url in ("https://127.0.0.1/a", "http://ftp.ebi.ac.uk/a", "https://ftp.ebi.ac.uk.evil/a", "https://user@ftp.ebi.ac.uk/a", "https://ftp.ebi.ac.uk:444/a", "file:///etc/passwd"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                public_url(url)
        with self.assertRaises(ValueError):
            RepositoryRedirect().redirect_request(None, None, 302, "redirect", {}, "https://localhost/private")


class PreparationTests(unittest.TestCase):
    """Require exact companion matches and safe, cancellable archive extraction."""

    def test_nested_archives_and_prefixed_triplets_preserve_raw_counts(self) -> None:
        """Prepare a GEO-style nested archive and import its original IDs and matrix."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            archive = root / "study.zip"
            inner = io.BytesIO()
            with tarfile.open(fileobj=inner, mode="w:gz") as tar:
                for name, body in {"GSM1_matrix.mtx.gz": gzip.compress(b"%%MatrixMarket matrix coordinate integer general\n2 2 2\n1 1 3\n2 2 5\n"), "GSM1_barcodes.tsv.gz": gzip.compress(b"001\n002\n"), "GSM1_features.tsv.gz": gzip.compress(b"g1\tA\tGene Expression\ng2\tB\tGene Expression\n")}.items():
                    entry = tarfile.TarInfo(name)
                    entry.size = len(body)
                    tar.addfile(entry, io.BytesIO(body))
            with zipfile.ZipFile(archive, "w") as zip_file:
                zip_file.writestr("sample.tar.gz", inner.getvalue())
            prepared = prepare_downloads(root, [archive], threading.Event())
            self.assertEqual(len(prepared["candidates"]), 1)
            matrix = prepare_counts(root / prepared["candidates"][0]["path"], None, None)
            self.assertEqual(list(matrix.obs_names), ["001", "002"])
            self.assertEqual(list(matrix.var_names), ["g1", "g2"])
            self.assertEqual(matrix.X.toarray().tolist(), [[3, 0], [0, 5]])

    def test_missing_companions_are_not_borrowed_from_other_samples(self) -> None:
        """Leave an incomplete prefix unresolved even if other barcode files exist."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            files = [root / name for name in ("a_matrix.mtx", "b_barcodes.tsv", "a_features.tsv")]
            for path in files:
                path.touch()
            result = prepare_downloads(root, files, threading.Event())
            self.assertFalse(any(item["format"] == "10x MTX" for item in result["candidates"]))
            self.assertIn("missing matching", result["warnings"][0])
            self.assertEqual(result["candidates"], [])

    def test_ambiguous_case_variants_are_not_silently_paired(self) -> None:
        """Keep duplicate case-insensitive companions unresolved instead of picking one."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            matrix, barcode, feature = (root / name for name in ("matrix.mtx", "barcodes.tsv", "features.tsv"))
            for file in (matrix, barcode, feature):
                file.touch()
            result = prepare_downloads(root, [matrix, barcode, barcode, feature], threading.Event())
            self.assertEqual(result["candidates"], [])
            self.assertIn("ambiguous", result["warnings"][0])

    def test_zip_traversal_and_tar_links_are_rejected(self) -> None:
        """Prevent unsafe members from creating files beyond their extraction root."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            bad_zip = root / "unsafe.zip"
            with zipfile.ZipFile(bad_zip, "w") as archive:
                archive.writestr("../escaped.csv", "bad")
            with self.assertRaises(ValueError):
                unpack(bad_zip, root / "zip", threading.Event())
            self.assertFalse((root / "escaped.csv").exists())
            bad_tar = root / "unsafe.tar"
            with tarfile.open(bad_tar, "w") as archive:
                item = tarfile.TarInfo("linked")
                item.type = tarfile.SYMTYPE
                item.linkname = "../escaped"
                archive.addfile(item)
            with self.assertRaises(ValueError):
                unpack(bad_tar, root / "tar", threading.Event())
            for name in ("C:/a", "a\\b", "/a", "a/../../b", "a/.. /b", "a/" * 65 + "b"):
                with self.assertRaises(ValueError):
                    safe_member(root, name)

    def test_archive_budget_is_shared_across_files_and_streams(self) -> None:
        """Apply one expanded byte allowance to ZIP entries and standalone gzip data."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            archive = root / "study.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("a.csv", b"1234")
            table = root / "b.csv.gz"
            table.write_bytes(gzip.compress(b"5678"))
            with patch("sc_analyst.datasets.MAX_EXTRACTED_BYTES", 7), self.assertRaisesRegex(ValueError, "Extraction exceeds"):
                prepare_downloads(root, [archive, table], threading.Event())
            self.assertFalse((root / "b.csv").exists())
            self.assertFalse(list(root.rglob("*.part")))

    def test_nested_archive_depth_and_directory_members_are_bounded(self) -> None:
        """Limit nesting and count directory-only entries too."""
        for limit, reason in (("MAX_DEPTH", "nesting"), ("MAX_MEMBERS", "entries")):
            with self.subTest(limit=limit), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
                root = Path(directory)
                archive = root / "study.zip"
                with zipfile.ZipFile(archive, "w") as handle:
                    handle.writestr("empty/", b"")
                    handle.writestr("nested.zip", b"unused")
                with patch("sc_analyst.datasets." + limit, 1), self.assertRaisesRegex(ValueError, reason):
                    prepare_downloads(root, [archive], threading.Event())

    def test_gzipped_csv_and_cancellation(self) -> None:
        """Decompress a supported table and stop before copying cancelled content."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            source = root / "counts.csv.gz"
            source.write_bytes(gzip.compress(b"cell_id,A\n001,3\n"))
            result = prepare_downloads(root, [source], threading.Event())
            matrix = prepare_counts(root / result["candidates"][0]["path"], None, None)
            self.assertEqual(list(matrix.obs_names), ["001"])
            source = root / "other.csv.gz"
            source.write_bytes(gzip.compress(b"cell_id,A\n002,4\n"))
            cancelled = threading.Event()
            cancelled.set()
            with self.assertRaises(InterruptedError):
                prepare_downloads(root, [source], cancelled)

    def test_standalone_gzipped_tsv_is_a_table_candidate(self) -> None:
        """Distinguish a complete compressed count table from MTX companion files."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            source = root / "counts.tsv.gz"
            source.write_bytes(gzip.compress(b"cell_id\tA\n001\t3\n"))
            prepared = prepare_downloads(root, [source], threading.Event())
            self.assertEqual(prepared["candidates"][0]["format"], "Table candidate")
            data = prepare_counts(root / prepared["candidates"][0]["path"], None, None)
            self.assertEqual(list(data.obs_names), ["001"])


class DownloadTests(unittest.TestCase):
    """Check durable downloads, cancellation, recovery and analysis provenance."""

    def test_completed_transfer_hashes_and_import_provenance(self) -> None:
        """Record source bytes and seal their accession manifest into the import checkpoint."""
        body = b"cell_id,A,B\n001,3,0\n002,0,5\n"
        file = file_record("https://ftp.ncbi.nlm.nih.gov/counts.csv", "counts.csv", len(body))
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            manager = DatasetDownloads(root / "public")
            try:
                with patch("sc_analyst.datasets.lookup_accession", return_value=catalog(file)), patch("sc_analyst.datasets.open_public", return_value=RepositoryResponse(body)):
                    lookup = manager.lookup("GSE123")
                    transfer = manager.start(lookup["id"], [file["id"]])
                    state = finished(manager, transfer["id"])
                self.assertEqual(state["status"], "ready")
                self.assertEqual(state["files"][0]["sha256"], hashlib.sha256(body).hexdigest())
                run = root / "run"
                run.mkdir()
                request = RunRequest(input_path=state["candidates"][0]["path"])
                write_json(run / "run.json", {"request": request.model_dump()})
                with patch.dict("os.environ", {"SC_DATA_ROOT": str(root), "SC_DOWNLOAD_ROOT": str(root / "public")}):
                    run_stage(run, "import")
                inputs = read_json(run / "import" / "inputs.json")
                self.assertEqual(inputs["public_dataset"]["accession"], "GSE123")
                self.assertEqual(inputs["n_cells"], 2)
                with self.assertRaises(ValueError):
                    manager.start(lookup["id"], ["unknown"])
                with self.assertRaises(ValueError):
                    manager.start(lookup["id"], [file["id"], file["id"]])
            finally:
                manager.shutdown()

    def test_disk_reserve_blocks_download_before_network_access(self) -> None:
        """Preserve the manifest and reject a transfer when free space is low."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = DatasetDownloads(Path(directory))
            file = file_record("https://ftp.ebi.ac.uk/counts.csv", "counts.csv", 1024)
            try:
                with patch("sc_analyst.datasets.lookup_accession", return_value=catalog(file)), patch("sc_analyst.datasets.open_public") as transfer:
                    lookup = manager.lookup("GSE123")
                    with patch("sc_analyst.datasets.shutil.disk_usage", return_value=Mock(free=1024)):
                        state = finished(manager, manager.start(lookup["id"], [file["id"]])["id"])
                    self.assertEqual(state["status"], "failed")
                    self.assertIn("disk space", state["error"])
                    transfer.assert_not_called()
            finally:
                manager.shutdown()

    def test_truncated_or_html_download_never_becomes_a_matrix(self) -> None:
        """Fail invalid transfers without exposing partial candidates for QC."""
        for response in (RepositoryResponse(b"short", length=99), RepositoryResponse(b"<html>error</html>", content_type="text/html")):
            with self.subTest(response=response), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
                manager = DatasetDownloads(Path(directory))
                try:
                    file = file_record("https://ftp.ebi.ac.uk/counts.csv", "counts.csv")
                    with patch("sc_analyst.datasets.lookup_accession", return_value=catalog(file)), patch("sc_analyst.datasets.open_public", return_value=response):
                        lookup = manager.lookup("GSE123")
                        state = finished(manager, manager.start(lookup["id"], [file["id"]])["id"])
                    self.assertEqual(state["status"], "failed")
                    self.assertEqual(state["candidates"], [])
                    self.assertEqual(list(manager.root.rglob("*.part")), [])
                finally:
                    manager.shutdown()

    def test_cancel_active_transfer_and_recover_interruption(self) -> None:
        """Cancel queued work, reject a second transfer and recover a restarted manifest."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            manager = DatasetDownloads(root)
            file = file_record("https://ftp.ebi.ac.uk/counts.csv", "counts.csv")
            try:
                with patch("sc_analyst.datasets.lookup_accession", return_value=catalog(file)), patch.object(manager.pool, "submit"):
                    lookup = manager.lookup("GSE123")
                    state = manager.start(lookup["id"], [file["id"]])
                    with self.assertRaises(ValueError):
                        manager.start(lookup["id"], [file["id"]])
                    manager.cancel(state["id"])
                    manager.run(state)
                self.assertEqual(manager.get(state["id"])["status"], "cancelled")
                state["status"] = "preparing"
                manager.save(state)
            finally:
                manager.shutdown()
            recovered = DatasetDownloads(root)
            try:
                self.assertEqual(recovered.get(state["id"])["status"], "interrupted")
            finally:
                recovered.shutdown()

    def test_proxy_encodes_accessions_and_rejects_path_injection(self) -> None:
        """Only forward fixed service routes and typed catalog/file selections."""
        with patch("sc_analyst.api.dataset_request", return_value={}) as relay:
            dataset_lookup("GSE123&path=/downloads")
            self.assertIn("GSE123%26path%3D%2Fdownloads", relay.call_args.args[0])
            for operation in (dataset_download_status, dataset_download_cancel):
                with self.assertRaises(ValueError):
                    operation("../lookup?accession=GSE123")
        with self.assertRaises(ValidationError):
            DownloadRequest(catalog_id="a" * 32, file_ids=["id"], url="https://example.com")
        with patch("sc_analyst.dataset_client.build_opener", return_value=Mock(open=Mock(side_effect=URLError("unavailable")))), self.assertRaisesRegex(ValueError, "local file import still works"):
            dataset_request("/downloads")

    def test_local_relay_disables_proxies_and_closes_error_responses(self) -> None:
        """Keep the desktop token off system proxies and release failed HTTP reads."""
        body = io.BytesIO(b'{"detail":"Choose files again."}')
        error = HTTPError("http://127.0.0.1/downloads", 400, "Invalid", {}, body)
        with patch.dict("os.environ", {"SC_DESKTOP_TOKEN": "a" * 64, "http_proxy": "http://proxy.invalid:8080"}), patch("sc_analyst.dataset_client.build_opener", return_value=Mock(open=Mock(side_effect=error))) as opener:
            with self.assertRaisesRegex(ValueError, "Choose files again"):
                dataset_request("/downloads")
            self.assertEqual(opener.call_args.args[0].proxies, {})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_header("X-sc-desktop-token"), "a" * 64)
        self.assertTrue(body.closed)

    def test_http_proxy_and_readonly_public_folder_integration(self) -> None:
        """Exercise both actual ASGI services and browse a prepared external data root."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            local, public = root / "data", root / "downloads"
            local.mkdir()
            file = file_record("https://ftp.ebi.ac.uk/counts.csv", "counts.csv")
            environment = {"SC_DATA_ROOT": str(local), "SC_DOWNLOAD_ROOT": str(public), "SC_RUN_ROOT": str(root / "runs")}
            with patch.dict("os.environ", environment), test_server(download_app) as service, patch.dict("os.environ", {"SC_DATASET_URL": service}), test_server(qc_app) as api:
                with patch("sc_analyst.datasets.lookup_accession", return_value=catalog(file)), patch("sc_analyst.datasets.open_public", return_value=RepositoryResponse(b"cell_id,A\n001,2\n")):
                    with urlopen(api + "/api/datasets/lookup?accession=GSE123", timeout=5) as response:
                        lookup = json.load(response)
                    request = Request(api + "/api/datasets/downloads", data=json.dumps({"catalog_id": lookup["id"], "file_ids": [file["id"]]}).encode(), headers={"Content-Type": "application/json"})
                    with urlopen(request, timeout=5) as response:
                        state = json.load(response)
                        self.assertEqual(response.status, 201)
                    deadline = time.monotonic() + 10
                    while state["status"] in {"queued", "downloading", "preparing"} and time.monotonic() < deadline:
                        time.sleep(0.01)
                        with urlopen(api + "/api/datasets/downloads/" + state["id"], timeout=5) as response:
                            state = json.load(response)
                self.assertEqual(state["status"], "ready")
                with urlopen(api + "/api/files", timeout=5) as response:
                    listing = json.load(response)
                self.assertEqual(listing["entries"], [{"name": "public", "path": "public", "directory": True}])
                with urlopen(api + "/api/files?path=public", timeout=5) as response:
                    listing = json.load(response)
                self.assertEqual(listing["path"], "public")
                self.assertTrue(listing["entries"][0]["path"].startswith("public/"))
                with self.assertRaises(HTTPError) as denied:
                    urlopen(Request(api + "/api/datasets/downloads", data=b"{}", headers={"Content-Type": "application/json", "Origin": "https://example.org"}), timeout=5)
                denied.exception.close()
                self.assertEqual(denied.exception.code, 403)
