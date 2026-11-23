"""Serve isolated synthetic inputs for the multi-sample browser regression."""

import os
from pathlib import Path

import uvicorn


def main() -> None:
    """Create small raw matrices inside the repository and run the test-only API."""
    repository = Path(__file__).resolve().parent.parent
    root = Path(os.environ["SC_TEST_ROOT"]).resolve()
    if not root.is_relative_to(repository / "results"):
        raise ValueError("Browser fixture output must stay inside repository results.")
    data = root / "data"
    data.mkdir(parents=True)
    for name, totals in (("A", [2, 4, 6, 8, 10]), ("B", [20, 40, 60, 80, 100])):
        rows = ["cell_id,MT-A,B,C"] + [f"{index:03d},0,{total // 2},{total // 2}" for index, total in enumerate(totals, start=1)]
        (data / (name + ".csv")).write_text("\n".join(rows) + "\n", encoding="utf-8")
    os.environ.update(SC_DATA_ROOT=str(data), SC_DOWNLOAD_ROOT=str(root / "public"), SC_RUN_ROOT=str(root / "runs"))
    from sc_analyst.api import app

    uvicorn.run(app, host=os.environ.get("SC_TEST_HOST", "0.0.0.0"), port=int(os.environ.get("SC_TEST_PORT", "8000")), log_config=None, log_level="critical", access_log=False)


if __name__ == "__main__":
    main()
