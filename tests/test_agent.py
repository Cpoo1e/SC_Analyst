"""Checks for fixed-slot QC policies, measured evidence and model-response repair."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import anndata as ad
import pandas as pd
from scipy import sparse

from sc_analyst.contracts import AgentReply, DatasetContext, PolicyFormatError, QCDecision, QCProposal, RunRequest, decision_slots, render_qc_code, tool_response_schema, validate_code
from sc_analyst.evidence import QCEvidence
from sc_analyst.llm import SYSTEM_PROMPT, TEMPLATE, local_models, make_plan, ollama, policy_request, unique_object, validate_decisions
from sc_analyst.reporting import threshold_rows
from sc_analyst.science import calculate_metrics, execute_filters
from sc_analyst.storage import read_json


def candidate(minimum: int | None = 1, genes: int | None = None) -> str:
    """Build expected literal QC calls without imposing unrelated thresholds."""
    return f"qc.apply_sample('a', min_genes={minimum!r}, max_genes=None, min_counts=None, max_counts=None, max_pct_mt=None)\nqc.filter_genes(min_cells={genes!r})\n"


def decision(value: float | None, method: str, evidence: list[str], **changes: Any) -> QCDecision:
    """Build reasoning without application-owned sample, parameter or unit metadata."""
    return QCDecision.model_validate({"value": value, "method": method, "rationale": "The available evidence does not independently establish poor quality.", "evidence": evidence, "missing_information": [], "percentile": None, **changes})


def policy(decisions: dict[str, QCDecision]) -> QCProposal:
    """Build a complete policy whose code will be bound by the application."""
    return QCProposal(explanation="A candidate policy for review.", methodology="Use measured evidence and retain cells when a bound is not justified.", decisions=decisions, information_requests=[])


class AgentTests(unittest.TestCase):
    """Exercise policy validation and the evidence loop without calling a real model."""

    def setUp(self) -> None:
        """Write a tiny input checkpoint and metric tables inside the repository."""
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name)
        for name in ("import", "metrics", "plan"):
            (self.run / name).mkdir()
        data = ad.AnnData(sparse.csr_matrix([[1., 0., 0.], [1., 1., 0.], [1., 1., 1.]]), obs=pd.DataFrame({"sample": ["a"] * 3}, index=["001", "002", "003"]), var=pd.DataFrame(index=["MT-A", "B", "C"]))
        data.write_h5ad(self.run / "import" / "counts.h5ad")
        cells, genes, self.summary = calculate_metrics(data, "MT-")
        cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        self.request = RunRequest(input_path="counts.csv", model="local", disabled=["max_genes", "min_counts", "max_counts", "max_pct_mt", "min_cells_per_gene"], dataset_context=DatasetContext(species="human", tissue="PBMC", preparation="whole_cell"))
        self.evidence = QCEvidence(self.run, self.request, self.summary)
        self.context = self.evidence.initial()

    def test_context_and_template_do_not_supply_standard_cutoffs(self) -> None:
        """Preserve context without numeric example anchors or fabricated metrics."""
        self.assertEqual(self.context["dataset_context"]["preparation"], "whole_cell")
        self.assertIsNone(self.context["dataset_context"]["assay"])
        self.assertIn("Every threshold is optional", SYSTEM_PROMPT)
        self.assertNotIn("min_genes=200", TEMPLATE.read_text(encoding="utf-8"))
        self.assertFalse(self.context["samples"]["a"]["metrics"]["pct_ribo"]["available"])

    def test_model_cannot_supply_slot_metadata_or_executable_code(self) -> None:
        """Reject model-supplied identities, units and duplicate executable policy values."""
        item = decision(None, "no_filter", []).model_dump()
        for field, value in {"sample": "another-sample", "parameter": "max_genes", "unit": "cells/gene"}.items():
            with self.subTest(field=field), self.assertRaises(ValueError):
                QCDecision.model_validate({**item, field: value})
        with self.assertRaises(ValueError):
            QCProposal.model_validate({**policy({"decision_001": decision(None, "no_filter", [])}).model_dump(), "code": candidate(None)})

    def test_mad_and_quantile_claims_require_verified_evidence(self) -> None:
        """Bind a measured integer gene bound and reject an unsupported percentile claim."""
        result = self.evidence.inspect_metric({"sample": "a", "metric": "n_genes", "mad_multiplier": 1, "direction": "min"})
        bound = next(fact for fact in result["facts"] if fact["statistic"] == "mad_bound")
        self.assertEqual(bound["value"], 1)
        self.evidence.call("preview_filters", {"values": {"decision_001": 1}})
        code, rows = validate_decisions(policy({"decision_001": decision(1., "mad", [bound["id"]])}), self.evidence)
        self.assertEqual(code, candidate())
        self.assertEqual(rows[0]["method"], "mad")
        self.assertEqual(rows[0]["unit"], "genes/cell")
        with self.assertRaisesRegex(ValueError, "percentile"):
            validate_decisions(policy({"decision_001": decision(1., "quantile", [bound["id"]], percentile=95.)}), self.evidence)

    def test_unknown_evidence_wrong_metric_and_unpreviewed_values(self) -> None:
        """Reject unknown citations, unrelated measurements and uninspected final values."""
        own = self.context["samples"]["a"]["metrics"]["n_genes"][0]["id"]
        other = self.context["samples"]["a"]["metrics"]["total_counts"][0]["id"]
        with self.assertRaisesRegex(ValueError, "preview_filters"):
            validate_decisions(policy({"decision_001": decision(1., "direct", [own])}), self.evidence)
        self.evidence.call("preview_filters", {"values": {"decision_001": 1}})
        for identifiers, value in [(["invented_fact"], 1.), ([other], 1.), ([own], 2.)]:
            with self.subTest(identifiers=identifiers, value=value), self.assertRaises(ValueError):
                validate_decisions(policy({"decision_001": decision(value, "direct", identifiers)}), self.evidence)

    def test_missing_context_requires_a_specific_question(self) -> None:
        """Abstain without applying a threshold while retaining useful questions."""
        with self.assertRaises(ValueError):
            decision(None, "insufficient_evidence", [])
        item = decision(None, "insufficient_evidence", [], missing_information=["Which populations are expected to have low detected-gene counts?"])
        self.evidence.call("preview_filters", {"values": {"decision_001": None}})
        code, rows = validate_decisions(policy({"decision_001": item}), self.evidence)
        self.assertEqual(code, candidate(None))
        self.assertIsNone(rows[0]["value"])

    def test_numeric_preview_and_final_policy_bind_identical_code(self) -> None:
        """Keep integer JSON inputs and validated floats equivalent for counts and percentages."""
        request = self.request.model_copy(update={"disabled": ["min_genes", "max_genes", "max_counts", "min_cells_per_gene"]})
        evidence = QCEvidence(self.run, request, self.summary)
        context = evidence.initial()
        result = evidence.call("preview_filters", {"values": {"decision_001": 0, "decision_002": 100}})
        items = {}
        for identifier, slot in evidence.slots.items():
            metric = "total_counts" if slot["parameter"] == "min_counts" else "pct_mt"
            cited = context["samples"]["a"]["metrics"][metric][0]["id"]
            items[identifier] = decision(-0.0 if metric == "total_counts" else 100., "direct", [cited])
        code, _ = validate_decisions(policy(items), evidence)
        self.assertIs(evidence.previews[code], result)
        self.assertIn("min_counts=0.0", code)
        self.assertIn("max_pct_mt=100.0", code)

    def test_all_automatic_filters_can_be_declined(self) -> None:
        """Require a reason for every slot without forcing any numeric threshold."""
        evidence = QCEvidence(self.run, RunRequest(input_path="counts.csv", model="local"), self.summary)
        values = {identifier: None for identifier in evidence.slots}
        evidence.call("preview_filters", {"values": values})
        code, rows = validate_decisions(policy({identifier: decision(None, "no_filter", []) for identifier in values}), evidence)
        self.assertEqual(code, candidate(None))
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(item["value"] is None for item in rows))
        self.assertEqual([(item["sample"], item["parameter"]) for item in rows if item["parameter"] == "min_cells_per_gene"], [("*", "min_cells_per_gene")])

    def test_gene_evidence_must_match_the_final_retained_population(self) -> None:
        """Reject stale gene prevalence and accept measurements for the final values."""
        request = self.request.model_copy(update={"disabled": ["max_genes", "min_counts", "max_counts", "max_pct_mt"]})
        evidence = QCEvidence(self.run, request, self.summary)
        first = evidence.call("preview_filters", {"values": {"decision_001": 2, "decision_002": 1}})
        final = evidence.call("preview_filters", {"values": {"decision_001": None, "decision_002": 1}})
        stale, current = (result["gene_prevalence"]["facts"][0]["id"] for result in (first, final))
        with self.assertRaisesRegex(ValueError, "own sample and metric"):
            validate_decisions(policy({"decision_001": decision(None, "no_filter", []), "decision_002": decision(1., "direct", [stale])}), evidence)
        code, rows = validate_decisions(policy({"decision_001": decision(None, "no_filter", []), "decision_002": decision(1., "direct", [current])}), evidence)
        self.assertEqual(code, candidate(None, 1))
        self.assertEqual(rows[1]["unit"], "cells/gene")

    def test_slot_ids_are_required_for_both_previews_and_policies(self) -> None:
        """Reject missing and invented slots instead of filling or discarding decisions."""
        self.evidence.call("preview_filters", {"values": {"decision_001": None}})
        for values, message in [({}, "missing.*decision_001"), ({"decision_001": None, "invented": None}, "unexpected.*invented")]:
            with self.subTest(values=values):
                with self.assertRaisesRegex(PolicyFormatError, message):
                    self.evidence.call("preview_filters", {"values": values})
                with self.assertRaisesRegex(PolicyFormatError, message):
                    validate_decisions(policy({identifier: decision(None, "no_filter", []) for identifier in values}), self.evidence)

    def test_template_rejects_fractional_gene_bounds_and_invalid_values(self) -> None:
        """Preserve whole-gene units and reject boolean or non-finite thresholds."""
        for value in (1.5, True, float("nan"), float("inf"), -1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.evidence.call("preview_filters", {"values": {"decision_001": value}})
        with self.assertRaises(ValueError):
            self.evidence.call("preview_filters", {"code": candidate()})

    def test_duplicate_json_keys_are_rejected_at_any_depth(self) -> None:
        """Never silently overwrite duplicate IDs, response fields or decision values."""
        for content in ('{"decisions":{},"decisions":{}}', '{"decisions":{"decision_001":{},"decision_001":{}}}', '{"decisions":{"decision_001":{"value":null,"value":1}}}'):
            with self.subTest(content=content), self.assertRaises(PolicyFormatError):
                json.loads(content, object_pairs_hook=unique_object)

    def test_arguments_are_specific_to_the_selected_tool(self) -> None:
        """Reject cross-tool fields, legacy code and wrapped decisions before dispatch."""
        cases = [
            ("inspect_gene_prevalence", {"sample": "a"}),
            ("inspect_gene_prevalence", {"values": {}}),
            ("preview_filters", {"code": candidate()}),
            ("preview_filters", {"decision_001": None}),
            ("preview_filters", {"values": {"decision_001": {"value": None}}}),
            ("inspect_metric", {"sample": "a", "metric": "n_genes", "percentile": True}),
            ("inspect_metric", {"sample": "a", "metric": "n_genes", "mad_multiplier": 2}),
            ("finish", {"values": {"decision_001": None}}),
        ]
        for name, arguments in cases:
            with self.subTest(name=name, arguments=arguments), self.assertRaises(ValueError) as raised:
                self.evidence.call(name, arguments)
            self.assertNotIn("Unknown tool or invalid tool arguments", str(raised.exception))
        with self.assertRaisesRegex(ValueError, "known sample.*unknown"):
            self.evidence.call("inspect_metric", {"sample": "unknown", "metric": "n_genes"})

    def test_optional_metric_arguments_are_normalized(self) -> None:
        """Accept omitted or null optional statistics without treating null as a bound."""
        reply = AgentReply.model_validate({"action": "inspect_metric", "arguments": {"sample": "a", "metric": "n_genes", "percentile": None, "mad_multiplier": None, "direction": None, "transform": "identity"}})
        self.assertEqual(reply.arguments, {"sample": "a", "metric": "n_genes"})
        self.assertTrue(self.evidence.call(reply.action, reply.arguments)["available"])
        self.assertIn("facts", self.evidence.call("inspect_gene_prevalence", {}))
        result = self.evidence.call("inspect_metric", {"sample": "a", "metric": "n_genes", "percentile": 50, "mad_multiplier": 1, "direction": "min"})
        self.assertTrue(any(item["statistic"] == "verified_quantile" for item in result["facts"]))
        self.assertTrue(any(item["statistic"] == "mad_bound" for item in result["facts"]))

    def test_invalid_tool_arguments_recover_with_specific_feedback(self) -> None:
        """Repair the reported tool failure and retain the failing call in the audit."""
        proposal = policy({"decision_001": decision(None, "no_filter", [])})
        cases = [{"action": "inspect_gene_prevalence", "arguments": {"sample": "a"}}, {"action": "preview_filters", "arguments": {"decision_001": None}}]
        for invalid in cases:
            with self.subTest(invalid=invalid):
                responses = [invalid, {"action": "preview_filters", "arguments": {"values": {"decision_001": None}}}, {"action": "finish", "arguments": {}}, proposal.model_dump()]
                encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
                with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded) as runtime:
                    code, audit = make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
                self.assertEqual(code, candidate(None))
                failed = audit["attempts"][0]
                self.assertEqual(failed["action"], invalid["action"])
                self.assertEqual(failed["arguments"], invalid["arguments"])
                self.assertIn(invalid["action"], failed["validation_error"])
                self.assertNotIn("Unknown tool or invalid tool arguments", failed["validation_error"])
                messages = runtime.call_args_list[1].args[1]["messages"]
                repair = next(json.loads(item["content"]) for item in messages if item["role"] == "user" and "validation_error" in json.loads(item["content"]))
                self.assertFalse(any(item["action"] == "preview_filters" for item in repair["action_examples"]))
                schema = runtime.call_args_list[0].args[1]["format"]
                choices = {item["properties"]["action"]["enum"][0]: item for item in schema["anyOf"]}
                self.assertEqual(set(choices), {"inspect_metric", "inspect_gene_prevalence", "preview_filters", "finish"})
                for action, choice in choices.items():
                    self.assertFalse(choice["additionalProperties"])
                    arguments = choice["properties"]["arguments"]
                    self.assertFalse(arguments["additionalProperties"])
                    if action in {"finish", "inspect_gene_prevalence"}:
                        self.assertEqual(arguments["properties"], {})
                values = choices["preview_filters"]["properties"]["arguments"]["properties"]["values"]
                self.assertEqual(values["required"], ["decision_001"])
                self.assertFalse(values["additionalProperties"])
                self.assertEqual(values["properties"]["decision_001"]["anyOf"][0]["type"], "integer")
                metrics = choices["inspect_metric"]["properties"]["arguments"]["properties"]
                self.assertEqual(metrics["sample"]["enum"], ["a"])
                self.assertNotIn("pct_ribo", metrics["metric"]["enum"])

    def test_agent_inspects_previews_and_requests_context(self) -> None:
        """Persist evidence, trusted report metadata and pause-worthy context questions."""
        question = "Which biological populations are expected to have low detected-gene counts?"
        proposal = policy({"decision_001": decision(None, "insufficient_evidence", [], missing_information=[question])})
        responses = [{"action": "inspect_metric", "arguments": {"sample": "a", "metric": "n_genes"}}, {"action": "preview_filters", "arguments": {"values": {"decision_001": None}}}, {"action": "finish", "arguments": {}}, proposal.model_dump()]
        encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local", "digest": "test-digest"}]), patch("sc_analyst.llm.ollama", side_effect=encoded) as runtime:
            code, audit = make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate(None))
        self.assertEqual(runtime.call_count, 4)
        self.assertTrue(audit["requires_review"])
        self.assertIn(question, audit["information_requests"])
        self.assertEqual(audit["dataset_context"]["tissue"], "PBMC")
        self.assertEqual(audit["rationales"][0]["sample"], "a")
        self.assertEqual(audit["rationales"][0]["id"], "decision_001")
        saved = read_json(self.run / "plan" / "attempts.json")
        self.assertIn("tool_result", saved["attempts"][0])
        self.assertEqual(saved["attempts"][-1]["phase"], "policy")
        plan = validate_code(code, ["a"], self.request.thresholds, True, self.request.disabled)
        row = next(item for item in threshold_rows(plan, self.request.model_dump(), audit, self.evidence.cells) if item["parameter"] == "min_genes")
        self.assertEqual(row["rationale"], proposal.decisions["decision_001"].rationale)
        self.assertEqual(row["missing_information"], [question])

    def test_policy_schema_requires_fixed_ids_and_forbids_extra_fields(self) -> None:
        """Constrain generation to exact sample slots and a single shared gene decision."""
        data = ad.read_h5ad(self.run / "import" / "counts.h5ad")
        data.obs["sample"] = ["sample-B", "sample-A", "sample-B"]
        data.var_names = ["A", "B", "C"]
        data.write_h5ad(self.run / "import" / "counts.h5ad")
        cells, genes, summary = calculate_metrics(data, "MT-")
        cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        request = RunRequest(input_path="counts.csv", model="local", thresholds={"min_genes": 1}, disabled=["min_counts", "max_counts"])
        expected = {"decision_001": {"sample": "sample-A", "parameter": "max_genes", "unit": "genes/cell"}, "decision_002": {"sample": "sample-B", "parameter": "max_genes", "unit": "genes/cell"}, "decision_003": {"sample": "*", "parameter": "min_cells_per_gene", "unit": "cells/gene"}}
        values = {identifier: None for identifier in expected}
        responses = [{"action": "preview_filters", "arguments": {"values": values}}, {"action": "finish", "arguments": {}}, policy({identifier: decision(None, "no_filter", []) for identifier in expected}).model_dump()]
        encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded) as runtime:
            code, audit = make_plan(request, summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(audit["context"]["decision_slots"], expected)
        reordered = {**summary, "samples": dict(reversed(list(summary["samples"].items())))}
        self.assertEqual(decision_slots(request, reordered), expected)
        bound = validate_code(code, list(summary["samples"]), request.thresholds, False, request.disabled)
        self.assertTrue(all(item["min_genes"] == 1 and item["max_pct_mt"] is None and item["min_counts"] is None for item in bound["samples"].values()))
        final = runtime.call_args_list[-1].args[1]
        self.assertEqual(json.loads(final["messages"][-2]["content"])["decision_slots"], expected)
        schema = final["format"]
        self.assertEqual(set(schema["properties"]), {"explanation", "methodology", "decisions", "information_requests"})
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["decisions"]["required"], list(expected))
        self.assertEqual(set(schema["properties"]["decisions"]["properties"]), set(expected))
        self.assertFalse(schema["properties"]["decisions"]["additionalProperties"])
        for identifier, definition in schema["properties"]["decisions"]["properties"].items():
            for variant in definition.get("anyOf", [definition]):
                self.assertFalse(variant["additionalProperties"])
                self.assertFalse({"sample", "parameter", "unit"} & variant["properties"].keys())
                fields = variant["properties"]
                self.assertNotIn("default", fields["value"])
                if "direct" in fields["method"]["enum"]:
                    self.assertNotIn("const", fields["value"])
                    self.assertEqual(fields["value"]["type"], "integer")
                    self.assertEqual(fields["evidence"]["minItems"], 1)
                elif "no_filter" in fields["method"]["enum"]:
                    self.assertEqual(fields["value"], {"const": None})

    def test_policy_request_binds_values_and_metric_specific_citations(self) -> None:
        """Exclude wrong-sample and wrong-metric facts while requiring numeric citations."""
        wrong_sample = self.evidence.fact("another-sample", "n_genes", "median", 2., population="input_cells")
        self.evidence.call("preview_filters", {"values": {"decision_001": 2}})
        requested = policy_request(self.evidence)
        self.assertEqual(requested["candidate_values"], {"decision_001": 2})
        facts = requested["decision_evidence"]["decision_001"]
        self.assertTrue(facts)
        self.assertTrue(all(item["sample"] == "a" and item["metric"] == "n_genes" for item in facts))
        self.assertNotIn(wrong_sample["id"], [item["id"] for item in facts])
        variants = requested["response_schema"]["properties"]["decisions"]["properties"]["decision_001"]["anyOf"]
        definition = next(item["properties"] for item in variants if item["properties"]["method"]["const"] == "direct")
        self.assertEqual(definition["value"], {"const": 2})
        self.assertEqual(definition["evidence"]["minItems"], 1)
        self.assertEqual(definition["evidence"]["items"]["enum"], [item["id"] for item in facts])
        quantiles = [item["properties"] for item in variants if item["properties"]["method"]["const"] == "quantile"]
        self.assertEqual([item["percentile"]["const"] for item in quantiles], [50.])
        self.assertTrue(all(item["properties"]["method"]["const"] != "mad" for item in variants))
        for item in quantiles:
            self.assertTrue(all(self.evidence.facts[identifier]["value"] == 2 for identifier in item["evidence"]["items"]["enum"]))

    def test_policy_schema_only_offers_measured_mad_bounds_in_the_right_direction(self) -> None:
        """Include matching lower MAD evidence without mislabelling the bound's direction."""
        result = self.evidence.inspect_metric({"sample": "a", "metric": "n_genes", "mad_multiplier": 1, "direction": "min"})
        bound = next(item for item in result["facts"] if item["statistic"] == "mad_bound")
        wrong = self.evidence.fact("a", "n_genes", "mad_bound", 1., direction="max", population="input_cells")
        self.evidence.call("preview_filters", {"values": {"decision_001": 1}})
        methods = policy_request(self.evidence)["decision_methods"]["decision_001"]
        self.assertEqual(next(item["evidence"] for item in methods if item["method"] == "mad"), [bound["id"]])
        self.assertNotIn(wrong["id"], next(item["evidence"] for item in methods if item["method"] == "mad"))
        self.assertFalse(any(item["method"] == "quantile" and item["percentile"] == 95 for item in methods))

    def test_invalid_quantile_claim_retries_with_a_verified_method_combination(self) -> None:
        """Correct a false percentile label while preserving the latest preview's value."""
        median = next(item["id"] for item in self.context["samples"]["a"]["metrics"]["n_genes"] if item["statistic"] == "median")
        responses = [
            {"action": "preview_filters", "arguments": {"values": {"decision_001": 2}}},
            {"action": "finish", "arguments": {}},
            policy({"decision_001": decision(2., "quantile", [median], percentile=95.)}).model_dump(),
            policy({"decision_001": decision(2., "quantile", [median], percentile=50.)}).model_dump(),
        ]
        encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded):
            code, audit = make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate(2))
        self.assertEqual([item["phase"] for item in audit["attempts"]], ["action", "action", "policy", "policy"])
        self.assertIn("percentile", audit["attempts"][2]["validation_error"])
        self.assertEqual(audit["rationales"][0]["percentile"], 50.)

    def test_policy_context_tracks_the_last_preview_even_when_revisited(self) -> None:
        """Use the last preview call instead of a candidate cache's insertion order."""
        for value in (1, 2, 1):
            self.evidence.call("preview_filters", {"values": {"decision_001": value}})
        self.assertEqual(policy_request(self.evidence)["candidate_values"], {"decision_001": 1})
        fact = self.context["samples"]["a"]["metrics"]["n_genes"][0]["id"]
        with self.assertRaisesRegex(PolicyFormatError, "latest preview_filters"):
            validate_decisions(policy({"decision_001": decision(2., "direct", [fact])}), self.evidence)
        self.assertEqual(validate_decisions(policy({"decision_001": decision(1., "direct", [fact])}), self.evidence)[0], candidate())

    def test_repeating_a_preview_does_not_create_new_evidence(self) -> None:
        """Reuse unchanged candidate results instead of inventing new fact identifiers."""
        first = self.evidence.call("preview_filters", {"values": {"decision_001": 1}})
        count = len(self.evidence.facts)
        again = self.evidence.call("preview_filters", {"values": {"decision_001": 1.0}})
        self.assertIs(again, first)
        self.assertEqual(len(self.evidence.facts), count)

    def test_stale_gene_citations_repair_without_repeating_actions(self) -> None:
        """Reproduce the saved failure after a changed candidate and cite its new population."""
        request = self.request.model_copy(update={"disabled": ["max_genes", "min_counts", "max_counts", "max_pct_mt"]})
        cell_fact = self.context["samples"]["a"]["metrics"]["n_genes"][0]["id"]
        calls = 0
        old_gene = ""
        current_gene = ""

        def reply(endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            """Return two previews, then an obsolete citation and a corrected final policy."""
            nonlocal calls, old_gene, current_gene
            calls += 1
            if calls == 1:
                result = {"action": "preview_filters", "arguments": {"values": {"decision_001": None, "decision_002": None}}}
            elif calls == 2:
                previous = json.loads(payload["messages"][-1]["content"])
                old_gene = previous["result"]["gene_prevalence"]["facts"][0]["id"]
                result = {"action": "preview_filters", "arguments": {"values": {"decision_001": 2, "decision_002": 1}}}
            elif calls == 3:
                previous = json.loads(payload["messages"][-1]["content"])
                current_gene = previous["result"]["gene_prevalence"]["facts"][0]["id"]
                result = {"action": "finish", "arguments": {}}
            else:
                prompt = json.loads(payload["messages"][-1]["content"])
                permitted = [item["id"] for item in prompt["decision_evidence"]["decision_002"]]
                self.assertIn(current_gene, permitted)
                self.assertNotIn(old_gene, permitted)
                if calls == 5:
                    self.assertEqual(prompt["candidate_values"], {"decision_001": 2, "decision_002": 1})
                citation = old_gene if calls == 4 else current_gene
                result = policy({"decision_001": decision(2., "direct", [cell_fact]), "decision_002": decision(1., "direct", [citation])}).model_dump()
            return {"message": {"content": json.dumps(result)}}

        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=reply):
            code, audit = make_plan(request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate(2, 1))
        self.assertEqual(calls, 5)
        self.assertEqual([item["phase"] for item in audit["attempts"]], ["action", "action", "action", "policy", "policy"])
        self.assertIn("decision_002", audit["attempts"][3]["validation_error"])
        self.assertIn("eligible IDs", audit["attempts"][3]["validation_error"])
        self.assertEqual(audit["rationales"][1]["evidence"], [current_gene])

    def test_null_candidate_remains_optional_without_inventing_citations(self) -> None:
        """Allow explained abstention when no metric facts have been requested."""
        evidence = QCEvidence(self.run, self.request, self.summary)
        evidence.call("preview_filters", {"values": {"decision_001": None}})
        requested = policy_request(evidence)
        self.assertEqual(requested["decision_evidence"]["decision_001"], [])
        definition = requested["response_schema"]["properties"]["decisions"]["properties"]["decision_001"]["properties"]
        self.assertEqual(definition["value"], {"const": None})
        self.assertEqual(definition["evidence"]["minItems"], 0)
        self.assertEqual(definition["evidence"]["maxItems"], 0)
        self.assertNotIn("direct", definition["method"]["enum"])

    def test_policy_format_errors_retry_the_policy_directly(self) -> None:
        """Correct malformed fixed-slot responses without restarting evidence collection."""
        proposal = policy({"decision_001": decision(None, "no_filter", [])})
        item = proposal.decisions["decision_001"].model_dump()
        duplicate = '{"explanation":"Review","methodology":"Retain","decisions":{"decision_001":' + json.dumps(item) + ',"decision_001":' + json.dumps(item) + '},"information_requests":[]}'
        cases = [policy({}).model_dump_json(), policy({"invented": decision(None, "no_filter", [])}).model_dump_json(), json.dumps({**proposal.model_dump(), "decisions": {"decision_001": {**item, "sample": "invented"}}}), duplicate, "null"]
        for content in cases:
            with self.subTest(content=content):
                responses = [json.dumps({"action": "preview_filters", "arguments": {"values": {"decision_001": None}}}), json.dumps({"action": "finish", "arguments": {}}), content, proposal.model_dump_json()]
                encoded = [{"message": {"content": value}} for value in responses]
                with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded) as runtime:
                    code, audit = make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
                self.assertEqual(code, candidate(None))
                self.assertEqual([item["phase"] for item in audit["attempts"]], ["action", "action", "policy", "policy"])
                self.assertIn("validation_error", audit["attempts"][2])
                self.assertNotIn("pydantic.dev", audit["attempts"][2]["validation_error"])
                repair = json.loads(runtime.call_args_list[-1].args[1]["messages"][-2]["content"])
                self.assertIn("complete corrected policy", repair["instruction"])
                self.assertEqual(repair["decision_slots"], self.evidence.slots)

    def test_repeated_invalid_policies_fail_without_defaulting_or_publishing(self) -> None:
        """Preserve failure audits when slots remain missing or the policy remains null."""
        for content in (policy({}).model_dump_json(), "null"):
            with self.subTest(content=content):
                responses = [json.dumps({"action": "preview_filters", "arguments": {"values": {"decision_001": None}}}), json.dumps({"action": "finish", "arguments": {}}), content, content]
                encoded = [{"message": {"content": value}} for value in responses]
                with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded), self.assertRaisesRegex(ValueError, "valid evidence-linked policy"):
                    make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
                self.assertFalse((self.run / "preview").exists())
                self.assertFalse((self.run / "plan" / "generated_qc.py").exists())
                saved = read_json(self.run / "plan" / "attempts.json")
                self.assertEqual(saved["attempts"][-1]["phase"], "policy")
                self.assertIn("validation_error", saved["attempts"][-1])

    def test_finish_requests_a_proposal_before_automatic_preview(self) -> None:
        """Allow a reasoned proposal before previewing and require explicit no-filter review."""
        for response in ({"action": "finish", "arguments": {}, "proposal": None}, {"action": "finish", "arguments": None}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                AgentReply.model_validate(response)
        self.assertEqual(AgentReply.model_validate({"action": "finish", "arguments": {}}).action, "finish")
        proposal = policy({"decision_001": decision(None, "no_filter", [])})
        responses = [{"action": "finish", "arguments": {}}, proposal.model_dump(), proposal.model_dump()]
        encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded):
            code, audit = make_plan(self.request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate(None))
        self.assertTrue(audit["no_filters_selected"])
        self.assertTrue(audit["requires_review"])
        self.assertEqual(audit["information_requests"], [])
        self.assertIn("candidate_preview", audit["attempts"][1])
        self.assertEqual(audit["attempts"][1]["policy_mode"], "proposal")
        self.assertEqual(audit["attempts"][2]["policy_mode"], "review")

    def test_proposal_can_replace_an_all_null_exploratory_preview(self) -> None:
        """Revise ineffective bounds after a baseline and reconcile each preview's gene citations."""
        request = self.request.model_copy(update={"disabled": ["max_genes", "min_counts", "max_counts", "max_pct_mt"]})
        cell_fact = next(item["id"] for item in self.context["samples"]["a"]["metrics"]["n_genes"] if item["statistic"] == "median")
        calls = 0
        baseline_gene = ""

        def reply(endpoint: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
            """Propose filters freely, then use automatically previewed gene facts."""
            nonlocal calls, baseline_gene
            calls += 1
            if calls == 1:
                result = {"action": "preview_filters", "arguments": {"values": {"decision_001": None, "decision_002": None}}}
            elif calls == 2:
                baseline_gene = json.loads(payload["messages"][-1]["content"])["result"]["gene_prevalence"]["facts"][0]["id"]
                result = {"action": "finish", "arguments": {}}
            else:
                prompt = json.loads(payload["messages"][-1]["content"])
                self.assertEqual(prompt["dataset_context"]["species"], "human")
                self.assertEqual(len(payload["messages"]), 2)
                if calls == 3:
                    self.assertNotIn("candidate_values", prompt)
                    self.assertIsNone(prompt["candidate_preview"]["resolved"]["samples"]["a"]["min_genes"])
                    self.assertNotIn("response_schema", prompt)
                    variants = payload["format"]["properties"]["decisions"]["properties"]["decision_001"]["anyOf"]
                    self.assertNotIn("const", variants[0]["properties"]["value"])
                    citation = baseline_gene
                else:
                    self.assertNotIn("candidate_values", prompt)
                    self.assertEqual(prompt["candidate_preview"]["resolved"]["samples"]["a"]["min_genes"], 1 if calls == 4 else 2)
                    self.assertEqual(prompt["candidate_preview"]["samples"]["a"]["retained"], 3 if calls == 4 else 2)
                    self.assertIn("Bounds are inclusive", prompt["instruction"])
                    current = [item["id"] for item in prompt["decision_evidence"]["decision_002"]]
                    self.assertNotIn(baseline_gene, current)
                    citation = current[0]
                result = policy({"decision_001": decision(1. if calls == 3 else 2., "direct", [cell_fact]), "decision_002": decision(1., "direct", [citation])}).model_dump()
            return {"message": {"content": json.dumps(result)}}

        with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=reply):
            code, audit = make_plan(request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate(2, 1))
        self.assertEqual(calls, 5)
        self.assertEqual(audit["candidate_preview"]["samples"]["a"]["retained"], 2)
        self.assertFalse(audit["no_filters_selected"])
        self.assertIn("candidate_preview", audit["attempts"][2])
        self.assertIn("candidate_preview", audit["attempts"][3])

    def test_investigation_requires_actionable_information(self) -> None:
        """Reject unexplained investigations and bare parameter names in both request lists."""
        for missing in ([], ["min_genes"], ["more data"], ["context"], ["notes"], ["unknown"], [""]):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                decision(None, "investigate", [], missing_information=missing)
        self.assertEqual(decision(None, "investigate", [], missing_information=["Inspect gene prevalence after cell filtering."]).method, "investigate")
        with self.assertRaises(ValueError):
            QCProposal.model_validate({**policy({}).model_dump(), "information_requests": ["max_pct_mt"]})

    def test_context_labels_become_questions_without_losing_unresolved_decisions(self) -> None:
        """Accept both failed-response shapes while preserving null filters, review and raw audit text."""
        labels = ["species", "tissue", "preparation", "assay"]
        questions = ["What is the species of the sample?", "What is the tissue type of the sample?", "What is the preparation method of the sample?", "What is the assay used for the experiment?"]
        request = RunRequest(input_path="counts.csv", model="local")
        values = {identifier: None for identifier in decision_slots(request, self.summary)}
        for root_requests in (labels, questions):
            with self.subTest(root_requests=root_requests):
                raw = policy({identifier: decision(None, "no_filter", []) for identifier in values}).model_dump()
                raw["information_requests"] = root_requests
                for item in raw["decisions"].values():
                    item["missing_information"] = labels
                responses = [{"action": "preview_filters", "arguments": {"values": values}}, {"action": "finish", "arguments": {}}, raw]
                encoded = [{"message": {"content": json.dumps(value)}} for value in responses]
                with patch("sc_analyst.llm.local_models", return_value=[{"name": "local"}]), patch("sc_analyst.llm.ollama", side_effect=encoded) as runtime:
                    code, audit = make_plan(request, self.summary, self.run / "plan" / "attempts.json", self.run)
                self.assertEqual(runtime.call_count, 3)
                self.assertEqual(code, candidate(None))
                self.assertTrue(audit["requires_review"])
                self.assertTrue(audit["no_filters_selected"])
                self.assertEqual(audit["information_requests"], questions)
                self.assertEqual(len(audit["rationales"]), 6)
                self.assertTrue(all(item["missing_information"] == questions and item["value"] is None for item in audit["rationales"]))
                self.assertFalse(any("validation_error" in item for item in audit["attempts"]))
                self.assertEqual(json.loads(audit["attempts"][-1]["response"]), raw)

    def test_context_question_normalization_keeps_specific_requests(self) -> None:
        """Expand only known context labels and retain actual questions and investigation steps."""
        question = "Were nuclei isolated from frozen tissue?"
        step = "Inspect gene prevalence after cell filtering."
        for method in ("no_filter", "investigate", "insufficient_evidence"):
            with self.subTest(method=method):
                item = decision(None, method, [], missing_information=[" Species? ", question, step, "species"])
                self.assertEqual(item.missing_information, ["What is the species of the sample?", question, step])

    def test_manual_policy_uses_the_same_binding_without_a_model(self) -> None:
        """Preserve fixed user thresholds without requesting automatic decisions."""
        request = self.request.model_copy(update={"thresholds": self.request.thresholds.model_copy(update={"min_genes": 1}), "model": None})
        with patch("sc_analyst.llm.local_models", side_effect=AssertionError("No model should be queried")):
            code, audit = make_plan(request, self.summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(code, candidate())
        self.assertEqual(render_qc_code(request, self.summary, {}), code)
        self.assertIsNone(audit["model"])
        self.assertEqual(audit["rationales"], [])

    def test_zero_mad_does_not_create_a_bound(self) -> None:
        """Leave a degenerate outlier calculation unset instead of inventing a cutoff."""
        self.evidence.cells["n_genes"] = 2
        result = self.evidence.inspect_metric({"sample": "a", "metric": "n_genes", "mad_multiplier": 3, "direction": "max"})
        self.assertIn("mad_bound_unavailable", result)
        self.assertFalse(any(fact["statistic"] == "mad_bound" for fact in result["facts"]))

    @unittest.skipUnless(os.environ.get("SC_TEST_OLLAMA_MODEL"), "Set SC_TEST_OLLAMA_MODEL to test an installed local runtime.")
    def test_local_runtime_cites_latest_numeric_gene_evidence(self) -> None:
        """Generate real numeric decisions after two previews without citing the old population."""
        model = os.environ["SC_TEST_OLLAMA_MODEL"]
        self.assertIn(model, [item["name"] for item in local_models()])
        request = self.request.model_copy(update={"disabled": ["max_genes", "min_counts", "max_counts", "max_pct_mt"]})
        evidence = QCEvidence(self.run, request, self.summary)
        evidence.initial()
        old = evidence.call("preview_filters", {"values": {"decision_001": None, "decision_002": None}})
        current = evidence.call("preview_filters", {"values": {"decision_001": 2, "decision_002": 1}})
        prompt = policy_request(evidence)
        response = ollama("/api/chat", {"model": model, "stream": False, "format": prompt["response_schema"], "options": {"temperature": 0, "seed": 0, "num_ctx": 8192}, "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": json.dumps(prompt)}]})
        proposal = QCProposal.model_validate(json.loads(response["message"]["content"], object_pairs_hook=unique_object))
        code, rows = validate_decisions(proposal, evidence)
        self.assertEqual(code, candidate(2, 1))
        cited = set(rows[1]["evidence"])
        self.assertTrue(cited)
        self.assertTrue(cited <= {fact["id"] for fact in current["gene_prevalence"]["facts"]})
        self.assertFalse(cited & {fact["id"] for fact in old["gene_prevalence"]["facts"]})

    @unittest.skipUnless(os.environ.get("SC_TEST_OLLAMA_MODEL"), "Set SC_TEST_OLLAMA_MODEL to test an installed local runtime.")
    def test_local_runtime_completes_an_all_automatic_policy(self) -> None:
        """Use supplied context to flag a deliberately damaged synthetic control without preset cutoffs."""
        data = ad.AnnData(sparse.csr_matrix([[1., 20., 25., 22., 24.], [1., 25., 23., 24., 22.], [1., 22., 24., 25., 21.], [2., 23., 25., 22., 24.], [1., 24., 22., 23., 25.], [40., 0., 0., 0., 0.]]), obs=pd.DataFrame({"sample": ["a"] * 6}, index=[f"{index:03d}" for index in range(1, 7)]), var=pd.DataFrame(index=["MT-A", "B", "C", "D", "E"]))
        data.write_h5ad(self.run / "import" / "counts.h5ad")
        cells, genes, summary = calculate_metrics(data, "MT-")
        cells.to_csv(self.run / "metrics" / "cells.tsv", sep="\t")
        genes.to_csv(self.run / "metrics" / "genes.tsv", sep="\t")
        context = self.request.dataset_context.model_copy(update={"assay": "Synthetic UMI count matrix; no chemistry-dependent effects simulated.", "notes": "Synthetic validation fixture: the final cell is a deliberately inserted damaged-cell control with only mitochondrial counts and no nuclear gene detection. The other five cells are valid controls. Propose measured QC that flags the damaged control. No numeric cutoffs are prescribed; cell types are not needed to recognize the known technical failure."})
        request = self.request.model_copy(update={"model": os.environ["SC_TEST_OLLAMA_MODEL"], "disabled": [], "dataset_context": context})
        code, audit = make_plan(request, summary, self.run / "plan" / "attempts.json", self.run)
        self.assertEqual(len(audit["rationales"]), 6)
        self.assertEqual(audit["attempts"][-1]["phase"], "policy")
        self.assertTrue(any(item.get("action") == "preview_filters" or item.get("candidate_preview") for item in audit["attempts"]))
        resolved = validate_code(code, ["a"], request.thresholds, True, [])
        self.assertEqual(resolved, audit["candidate_preview"]["resolved"])
        self.assertFalse(audit["no_filters_selected"])
        self.assertGreater(audit["candidate_preview"]["samples"]["a"]["retained"], 0)
        self.assertLess(audit["candidate_preview"]["samples"]["a"]["retained"], 6)
        applied = execute_filters(code, data, cells)
        self.assertFalse(applied.cell_mask[-1])
        self.assertTrue(applied.cell_mask[:-1].any())

    @unittest.skipUnless(os.environ.get("SC_TEST_OLLAMA_MODEL"), "Set SC_TEST_OLLAMA_MODEL to test an installed local runtime.")
    def test_local_runtime_obeys_tool_schema(self) -> None:
        """Verify real local generation accepts the schema and respects each tool's arguments."""
        model = os.environ["SC_TEST_OLLAMA_MODEL"]
        self.assertIn(model, [item["name"] for item in local_models()])
        schema = tool_response_schema(self.evidence.samples, self.evidence.slots, ["n_genes", "total_counts", "pct_mt"])
        examples = [
            {"action": "inspect_metric", "arguments": {"sample": "a", "metric": "n_genes"}},
            {"action": "inspect_gene_prevalence", "arguments": {}},
            {"action": "preview_filters", "arguments": {"values": {"decision_001": None}}},
            {"action": "finish", "arguments": {}},
        ]
        for expected in examples:
            with self.subTest(action=expected["action"]):
                response = ollama("/api/chat", {"model": model, "stream": False, "format": schema, "options": {"temperature": 0, "seed": 0, "num_ctx": 4096, "num_predict": 256}, "messages": [{"role": "system", "content": "Return the requested tool call as JSON, obeying the supplied schema."}, {"role": "user", "content": json.dumps({"requested_call": expected, "response_schema": schema})}]})
                reply = AgentReply.model_validate(json.loads(response["message"]["content"], object_pairs_hook=unique_object))
                self.assertEqual(reply.model_dump(), expected)
                if reply.action != "finish":
                    self.assertIsInstance(self.evidence.call(reply.action, reply.arguments), dict)
