"""Serve an isolated, authenticated copy of a completed scaling fixture for UI timing."""

import json
import os
from pathlib import Path
import socket
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import OUTPUT, memory, memory_guard


def main() -> None:
    """Expose only loopback test data and report the private fixture address."""
    kernel, handle = memory_guard()
    import uvicorn
    from sc_analyst.storage import environment, now, read_json, write_json

    run_id = uuid4().hex
    root = OUTPUT / "browser-runs"
    target = root / run_id
    target.mkdir(parents=True)
    measured = read_json(OUTPUT / "scale_100000_1_per_sample.json")
    source = Path(measured.get("run_directory", "results/validation/runs/scale_100000_1_per_sample"))
    if not source.is_absolute():
        source = Path(__file__).resolve().parent.parent / source
    for file in source.rglob("*"):
        relative = file.relative_to(source)
        if file.is_file() and relative.parts[0] in {"import", "metrics", "plan", "preview", "export"}:
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(file, destination)
    manifest = read_json(source / "run.json")
    manifest.update(id=run_id, parent_id=None, status="completed", stage=None, events=[], error=None, pause_reason=None,
                    created_at=now(), updated_at=now(), environment=environment())
    write_json(target / "run.json", manifest)
    os.environ.update(SC_RUN_ROOT=str(root), SC_DESKTOP="1", SC_DESKTOP_TOKEN=os.environ["SC_BENCH_TOKEN"],
                      NUMBA_CACHE_DIR=str(OUTPUT / "numba"), MPLCONFIGDIR=str(OUTPUT / "matplotlib"))
    from sc_analyst.api import app

    @app.get("/bench-memory")
    def peak_memory() -> dict[str, float]:
        """Expose OS peak counters for this opt-in benchmark process only."""
        return memory(kernel, handle)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        print(json.dumps({"origin": origin, "run_id": run_id}), flush=True)
        uvicorn.Server(uvicorn.Config(app, log_level="critical", access_log=False, log_config=None)).run(sockets=[listener])


if __name__ == "__main__":
    main()
