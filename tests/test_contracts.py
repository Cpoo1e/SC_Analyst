"""Checks for the deliberately restricted saved filtering-code contract."""

import unittest

from sc_analyst.contracts import Thresholds, validate_code


def script(sample: str = "a", min_genes: int = 1, mt: float | None = 20.0) -> str:
    """Build a small valid script for contract edge cases."""
    return f"qc.apply_sample({sample!r}, min_genes={min_genes}, max_genes=None, min_counts=None, max_counts=None, max_pct_mt={mt!r})\nqc.filter_genes(min_cells=1)\n"


class CodeContractTests(unittest.TestCase):
    """Protect execution boundaries and explicit user decisions."""

    def test_rejects_arbitrary_python(self) -> None:
        """Reject imports, introspection, expressions and expanded arguments."""
        attacks = ["import os", "qc.__class__()", "open('/tmp/file')", "qc.filter_genes(min_cells=1+1)", "qc.filter_genes(**{})", "qc.filter_genes(min_cells=True)", "x = 1", "qc.filter_genes(min_cells=float('nan'))"]
        for code in attacks:
            with self.subTest(code=code), self.assertRaises(ValueError):
                validate_code(code, ["a"], Thresholds(), True)

    def test_locked_and_disabled_values(self) -> None:
        """Prevent saved code from changing fixed values or enabling disabled filters."""
        with self.assertRaises(ValueError):
            validate_code(script(), ["a"], Thresholds(min_genes=2), True)
        with self.assertRaises(ValueError):
            validate_code(script(), ["a"], Thresholds(), True, ["max_pct_mt"])
        plan = validate_code(script(mt=None), ["a"], Thresholds(min_genes=1), False, ["max_pct_mt"])
        self.assertIsNone(plan["samples"]["a"]["max_pct_mt"])

    def test_requires_exact_sample_coverage(self) -> None:
        """Reject unknown samples, missing samples and duplicate application."""
        with self.assertRaises(ValueError):
            validate_code(script(), ["a", "b"], Thresholds(), True)
        with self.assertRaises(ValueError):
            validate_code(script("unknown"), ["a"], Thresholds(), True)
        with self.assertRaises(ValueError):
            validate_code(script().splitlines()[0] + "\n" + script(), ["a"], Thresholds(), True)

    def test_rejects_unavailable_mt_and_inverted_ranges(self) -> None:
        """Reject unsupported mitochondrial decisions and contradictory bounds."""
        with self.assertRaises(ValueError):
            validate_code(script(), ["a"], Thresholds(), False)
        with self.assertRaises(ValueError):
            Thresholds(min_genes=10, max_genes=2)

    def test_sample_identifiers_are_data(self) -> None:
        """Allow literal unusual sample IDs without treating them as Python."""
        sample = "sample'); __import__('os') #"
        plan = validate_code(script(sample), [sample], Thresholds(), True)
        self.assertIn(sample, plan["samples"])
