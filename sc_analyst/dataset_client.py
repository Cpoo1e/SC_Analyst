"""Relay fixed dataset operations while keeping the QC worker offline."""

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def dataset_request(path: str, body: dict[str, Any] | None = None) -> Any:
    """Call the internal dataset service and preserve actionable failures."""
    base = os.environ.get("SC_DATASET_URL", "http://datasets:8001")
    data = json.dumps(body).encode() if body is not None else None
    request = Request(base.rstrip("/") + path, data=data, headers={"Content-Type": "application/json"})
    if os.environ.get("SC_DESKTOP_TOKEN"):
        request.add_header("X-SC-Desktop-Token", os.environ["SC_DESKTOP_TOKEN"])
    try:
        with urlopen(request, timeout=100) as response:
            return json.load(response)
    except HTTPError as error:
        try:
            detail = json.load(error).get("detail", "Dataset lookup or download failed.")
        except (ValueError, OSError):
            detail = "The dataset service returned an unreadable response."
        raise ValueError(detail if isinstance(detail, str) else "The selected dataset request is invalid.") from error
    except (URLError, TimeoutError, OSError) as error:
        remedy = "Restart SC_Analyst" if os.environ.get("SC_DESKTOP") == "1" else "Start the datasets Docker service"
        raise ValueError(f"The dataset service is unavailable. {remedy}; local file import still works.") from error
