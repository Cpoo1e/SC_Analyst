"""Protect desktop session isolation, local paths and bundled-service startup."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from sc_analyst import __version__
from sc_analyst.api import app
from sc_analyst.desktop import configure
from sc_analyst.contracts import RunRequest
from sc_analyst.runs import RunManager
from sc_analyst.worker import input_path
from sc_analyst import api, dataset_service


async def request_app(headers: list[tuple[bytes, bytes]], method: str = "GET", path: str = "/api/app", body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    """Exercise the real middleware without opening an unauthenticated network service."""
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        """Provide the optional JSON request body."""
        return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        """Capture status and JSON from the ASGI response."""
        messages.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": method, "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "headers": [(b"host", b"127.0.0.1:8123"), (b"content-type", b"application/json"), *headers], "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8123)}
    await app(scope, receive, send)
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, json.loads(body)


class DesktopTests(unittest.TestCase):
    """Keep desktop privileges explicit and Docker input confinement intact."""

    def test_qc_report_page_waits_for_the_completed_rules_checkpoint(self) -> None:
        """Redirect unfinished report URLs without treating a running plan as complete."""
        identifier = "a" * 32
        for completed, stage in (([], "import"), (["import", "metrics"], "plan")):
            with self.subTest(completed=completed), patch.object(api, "jobs", return_value=Mock(get=Mock(return_value={"completed": completed, "stage": stage}))):
                response = api.qc_page(identifier)
                self.assertEqual(response.status_code, 303)
                self.assertEqual(response.headers["location"], f"/?run={identifier}")
        with patch.object(api, "jobs", return_value=Mock(get=Mock(return_value={"completed": ["import", "metrics", "plan"]}))):
            response = api.qc_page(identifier)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(Path(response.path), api.STATIC / "qc.html")

    def test_history_routes_validate_names_and_require_matching_confirmation(self) -> None:
        """Exercise real validation, authentication and permanent removal routes."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = RunManager(Path(directory))
            with patch.object(manager, "start"):
                run = manager.create(RunRequest(input_path="counts.csv"))
            identifier = run["id"]
            headers = [(b"x-sc-desktop-token", b"a" * 64)]
            with patch.object(api, "jobs", return_value=manager), patch.dict(os.environ, {"SC_DESKTOP_TOKEN": "a" * 64}):
                self.assertEqual(asyncio.run(request_app([], "POST", f"/api/runs/{identifier}/rename", {"name": "Blocked"}))[0], 401)
                for name in ("", "  ", "\x00", "x" * 121, 12):
                    status, _ = asyncio.run(request_app(headers, "POST", f"/api/runs/{identifier}/rename", {"name": name}))
                    self.assertEqual(status, 422)
                status, renamed = asyncio.run(request_app(headers, "POST", f"/api/runs/{identifier}/rename", {"name": "  Donor A  "}))
                self.assertEqual(status, 200)
                self.assertEqual(renamed["name"], "Donor A")
                self.assertEqual(RunManager(Path(directory)).get(identifier)["name"], "Donor A")
                for body in ({}, {"run_id": identifier, "confirmed": False}, {"run_id": identifier, "confirmed": 1}, {"run_id": identifier, "confirmed": "true"}):
                    self.assertEqual(asyncio.run(request_app(headers, "POST", f"/api/runs/{identifier}/remove", body))[0], 422)
                self.assertEqual(asyncio.run(request_app(headers, "POST", f"/api/runs/{identifier}/remove", {"run_id": "b" * 32, "confirmed": True}))[0], 400)
                self.assertTrue(manager.path(identifier).is_dir())
                status, removed = asyncio.run(request_app(headers, "POST", f"/api/runs/{identifier}/remove", {"run_id": identifier, "confirmed": True}))
                self.assertEqual(status, 200)
                self.assertEqual(removed, {"removed": True, "cleanup_pending": False})

    def test_lifespans_stop_both_coordinators_on_failure(self) -> None:
        """An exception inside either service still closes its background work."""
        async def fail_service(service: Any) -> None:
            """Exit a live service through an exception instead of normal shutdown."""
            async with service.lifespan(service.app):
                raise RuntimeError("interrupted")

        for service, factory, attribute in ((api, "RunManager", "manager"), (dataset_service, "DatasetDownloads", "downloads")):
            coordinator = Mock()
            with self.subTest(service=service.__name__), patch.object(service, factory, return_value=coordinator):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    asyncio.run(fail_service(service))
                coordinator.shutdown.assert_called_once()
                self.assertIsNone(getattr(service, attribute))

    def test_history_summary_omits_large_settings_but_preserves_default_api(self) -> None:
        """Keep sidebar polling small while full manifests remain available."""
        manifest = {"id": "a" * 32, "parent_id": None, "created_at": "2026-11-25", "status": "paused", "request": {"input_path": "", "inputs": [{"sample_id": "A", "input_path": "A.csv", "metadata_path": "labels.csv"}]}, "events": [{"message": "full history"}], "environment": {"numpy": "test"}}
        with patch.object(api, "jobs", return_value=Mock(list_runs=Mock(return_value=[manifest]))):
            self.assertEqual(api.list_runs(), [manifest])
            summary = api.list_runs(summary=True)[0]
            self.assertEqual(summary["request"], {"input_path": "", "inputs": [{"sample_id": "A"}]})
            self.assertNotIn("events", summary)
            self.assertNotIn("environment", summary)
            self.assertEqual(summary["status"], "paused")

    def test_desktop_requires_token_for_read_requests_and_checks_write_origins(self) -> None:
        """Block other local browser sessions even when they know the backend port."""
        with patch.dict(os.environ, {"SC_DESKTOP": "1", "SC_DESKTOP_TOKEN": "a" * 64}):
            self.assertEqual(asyncio.run(request_app([]))[0], 401)
            self.assertEqual(asyncio.run(request_app([(b"x-sc-desktop-token", b"wrong")]))[0], 401)
            status, info = asyncio.run(request_app([(b"x-sc-desktop-token", b"a" * 64)]))
            self.assertEqual(status, 200)
            self.assertEqual(info, {"name": "SC_Analyst", "version": __version__, "desktop": True})
            self.assertEqual(asyncio.run(request_app([(b"x-sc-desktop-token", b"a" * 64), (b"origin", b"https://unrelated.example")], "POST"))[0], 403)

    def test_desktop_configuration_keeps_writable_data_outside_installation(self) -> None:
        """Place runs, downloads and scientific caches in the chosen user-data directory."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory, patch.dict(os.environ):
            root = configure({"data_directory": directory, "token": "b" * 64})
            for key in ("SC_RUN_ROOT", "SC_DATA_ROOT", "SC_DOWNLOAD_ROOT", "NUMBA_CACHE_DIR", "MPLCONFIGDIR", "TEMP", "TMP"):
                self.assertTrue(Path(os.environ[key]).is_relative_to(root))
                self.assertTrue(Path(os.environ[key]).is_dir())
            self.assertEqual(os.environ["SC_OLLAMA_URL"], "http://127.0.0.1:11434")
            with self.assertRaises(ValueError):
                configure({"data_directory": directory, "token": "short"})

    def test_absolute_inputs_require_desktop_mode(self) -> None:
        """Allow native selections without weakening the mounted Docker input boundary."""
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory).resolve()
            (root / "mounted").mkdir()
            path = root / "counts.csv"
            path.write_text("cell_id,gene\n001,2\n", encoding="utf-8")
            with patch.dict(os.environ, {"SC_DATA_ROOT": str(root / "mounted"), "SC_DESKTOP": "0"}):
                with self.assertRaises(ValueError):
                    input_path(str(path))
                os.environ["SC_DESKTOP"] = "1"
                self.assertEqual(input_path(str(path)), path)
                with self.assertRaises(ValueError):
                    input_path(str(root / "missing.csv"))
