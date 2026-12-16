"""Export compact, non-cell-level validation measurements for repository review."""

import json
from datetime import date
from pathlib import Path
import platform
import sys
import ctypes as ct
import re
import winreg

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate import OUTPUT, ROOT, cases


def machine_info() -> dict[str, str | float]:
    """Read the current Windows CPU description and physical RAM without extra dependencies."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
        cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    status = ct.create_string_buffer(64)
    ct.c_uint32.from_buffer(status).value = 64
    if not ct.windll.kernel32.GlobalMemoryStatusEx(status):
        raise ct.WinError()
    return {"cpu": cpu, "host_ram_gib": ct.c_uint64.from_buffer(status, 8).value / 1024**3}


def main() -> None:
    """Keep reproducibility evidence in Git while leaving all matrices and detailed logs ignored."""
    measurements = []
    fingerprints = []
    for case in cases():
        raw = json.loads((OUTPUT / (case["name"] + ".json")).read_text())
        if (raw.get("failed") or raw.get("exit_code") != 0 or not raw.get("integrity_passed")
                or not raw.get("independent_cell_metrics_passed") or not raw.get("independent_source_counts_passed")):
            raise ValueError("Validation is incomplete for " + case["name"])
        fingerprint = raw["source_sha256"]
        if fingerprint not in fingerprints:
            fingerprints.append(fingerprint)
        item = {"case": {key: value for key, value in case.items() if key != "path"}, "input": raw["input"],
                "retention": raw["retention"], "seconds": raw["seconds"], "wall_seconds_including_verification": raw["wall_seconds"],
                "pipeline_peak_rss_mib": raw["cumulative_peaks"]["export"]["peak_rss_mib"],
                "whole_case_peak_rss_mib": raw["peak_rss_mib"], "peak_job_commit_mib": raw["peak_job_commit_mib"],
                "source_fingerprint": fingerprints.index(fingerprint), "integrity_passed": raw["integrity_passed"],
                "independent_cell_metrics_passed": raw["independent_cell_metrics_passed"], "independent_source_counts_passed": raw["independent_source_counts_passed"]}
        item["scientific_stage_seconds"] = sum(raw["seconds"].get(stage, 0) for stage in ("import", "metrics", "doublets", "plan", "preview", "export"))
        item["illustrative_bounds"] = {row["parameter"]: row["value"] for row in raw["policy"]["rationales"] if row["sample"] != "*"}
        if case.get("samples", 1) > 1:
            item.pop("illustrative_bounds")
        if "doublet_reference" in raw:
            reference = raw["doublet_reference"]
            item["doublet_reference"] = {key: value for key, value in reference.items() if key != "scoring"}
            item["automatic_doublet_threshold"] = reference["scoring"]["groups"]["capture_1"]["auto_threshold"]
        measurements.append(item)
    by_name = {item["case"]["name"]: item for item in measurements}
    for count in (10, 100):
        assert by_name[f"scale_inputs_{count}"]["retention"] == by_name[f"scale_30000_{count}_per_sample"]["retention"]
    profiles = [OUTPUT / name for name in ("plan-profile.txt", "plan-profile-batched.txt")]
    profile_times = [float(re.search(r"in ([0-9.]+) seconds", file.read_text()).group(1)) for file in profiles] if all(file.exists() for file in profiles) else None
    summary = {"date": date.today().isoformat(), "platform": platform.platform(), **machine_info(), "job_commit_limit_gib": 7, "blas_openmp_threads": 1,
               "environment": raw["environment"], "source_fingerprints": fingerprints,
               "sources": json.loads((OUTPUT / "sources.json").read_text()), "measurements": measurements,
               "browser_100k": json.loads((OUTPUT / "browser.json").read_text()),
               "plan_profile": {"cells": 30000, "samples": 100, "before_seconds": profile_times[0], "after_seconds": profile_times[1],
                                "measured_on": "2026-12-09", "event_count": 502, "paired_runs": 1} if profile_times else None}
    (ROOT / "benchmarks" / "results.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
