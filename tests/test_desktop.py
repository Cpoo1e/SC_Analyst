"""Protect desktop session isolation, local paths and bundled-service startup."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from sc_analyst import __version__
from sc_analyst.api import app
from sc_analyst.desktop import configure
from sc_analyst.worker import input_path


async def request_app(headers: list[tuple[bytes, bytes]], method: str = "GET") -> tuple[int, dict[str, Any]]:
    """Exercise the real middleware without opening an unauthenticated network service."""
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        """Provide the empty application-info request body."""
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        """Capture status and JSON from the ASGI response."""
        messages.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": method, "scheme": "http", "path": "/api/app", "raw_path": b"/api/app", "query_string": b"", "headers": [(b"host", b"127.0.0.1:8123"), *headers], "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8123)}
    await app(scope, receive, send)
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, json.loads(body)


class DesktopTests(unittest.TestCase):
    """Keep desktop privileges explicit and Docker input confinement intact."""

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
