"""Run the bundled local services for an authenticated Electron session."""

import asyncio
import json
import os
import socket
import sys
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any


def configure(settings: dict[str, Any]) -> Path:
    """Keep desktop projects and runtime caches outside the installed application."""
    root = Path(settings["data_directory"]).resolve()
    token = settings["token"]
    if not isinstance(token, str) or len(token) < 64:
        raise ValueError("A private desktop session token is required.")
    paths = {"SC_RUN_ROOT": "runs", "SC_DATA_ROOT": "data", "SC_DOWNLOAD_ROOT": "downloads", "NUMBA_CACHE_DIR": "cache/numba", "MPLCONFIGDIR": "cache/matplotlib", "TMP": "cache/tmp", "TEMP": "cache/tmp", "TMPDIR": "cache/tmp"}
    for name, directory in paths.items():
        path = root / directory
        path.mkdir(parents=True, exist_ok=True)
        os.environ[name] = str(path)
    os.environ.update(SC_DESKTOP="1", SC_DESKTOP_TOKEN=token, SC_OLLAMA_URL="http://127.0.0.1:11434", PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    return root


async def serve() -> None:
    """Expose one loopback server and stop it when its owning desktop process exits."""
    configure(json.loads(sys.stdin.buffer.readline()))
    import uvicorn
    from sc_analyst import api, dataset_service

    @asynccontextmanager
    async def lifespan(app: Any) -> AsyncIterator[None]:
        """Start and stop both coordinators within the desktop service lifetime."""
        async with dataset_service.lifespan(dataset_service.app), api.lifespan(app):
            yield

    api.app.router.lifespan_context = lifespan
    api.app.mount("/internal/datasets", dataset_service.app)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        os.environ["SC_DATASET_URL"] = origin + "/internal/datasets"
        server = uvicorn.Server(uvicorn.Config(api.app, log_level="error", access_log=False, log_config=None))

        def watch_parent() -> None:
            """Request graceful service shutdown when Electron closes its input pipe."""
            sys.stdin.buffer.read()
            server.should_exit = True

        threading.Thread(target=watch_parent, daemon=True).start()
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not server.started and not task.done():
            await asyncio.sleep(0.05)
        if server.started:
            sys.stdout.write(json.dumps({"origin": origin}) + "\n")
            sys.stdout.flush()
        await task


if __name__ == "__main__":
    asyncio.run(serve())
