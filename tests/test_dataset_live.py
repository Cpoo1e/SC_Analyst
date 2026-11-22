"""Opt-in repository contract checks using metadata and a tiny annotation file."""

import os
import tempfile
import time
import unittest
from pathlib import Path

from sc_analyst.datasets import DatasetDownloads, geo_study


@unittest.skipUnless(os.environ.get("SC_DATASET_LIVE") == "1", "Explicit public-repository integration check")
class LiveDatasetTests(unittest.TestCase):
    """Verify current GEO/BioStudies responses without downloading large matrices."""

    def test_geo_metadata_and_biostudies_small_file_transfer(self) -> None:
        """Resolve real records and download the small published study-design file."""
        study = geo_study("GSE108097")
        self.assertEqual(study["accession"], "GSE108097")
        self.assertTrue(study["related"])
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            manager = DatasetDownloads(Path(directory))
            try:
                catalog = manager.lookup("E-MTAB-5061")
                self.assertEqual(len(catalog["studies"]), 1, catalog["checked"])
                file = next(item for item in catalog["studies"][0]["files"] if item["name"].endswith(".idf.txt"))
                self.assertLess(file["size"], 20000)
                state = manager.start(catalog["id"], [file["id"]])
                deadline = time.monotonic() + 90
                while state["status"] in {"queued", "downloading", "preparing"} and time.monotonic() < deadline:
                    time.sleep(0.1)
                    state = manager.get(state["id"])
                self.assertEqual(state["status"], "ready", state.get("error"))
                self.assertEqual(state["files"][0]["downloaded_bytes"], file["size"])
                self.assertTrue(state["files"][0]["sha256"])
                self.assertEqual(state["candidates"], [])
            finally:
                manager.shutdown()
