"""独立工具、Agent 注入、统一结论和构建规则描述的回归。"""

import json
import tempfile
import unittest
from pathlib import Path

from audit_agent.agents import default_agents
from audit_agent.business_rules.decision import Decision
from audit_agent.contracts.official_protocol import decision_fields
from audit_agent.io.rule_artifacts import build_policy, read_artifact, write_artifact
from audit_agent.tools import ToolRegistry, ToolResult
from audit_agent.workflows.audit_pipeline import AuditPipeline

from test_packaging_certificate import CONFIG, CONTRACTS, DIGEST, RULES, fixture


class FrameworkInterfacesTests(unittest.TestCase):
    def test_independent_tool_uses_result_while_callable_api_stays_usable(self):
        class DocumentTool:
            def run(self, document):
                return ToolResult(data={"document": document})

        original = ToolRegistry().with_tool("legacy", str.upper)
        configured = original.with_tool("document", DocumentTool())
        self.assertEqual("TEXT", configured.call("legacy", "text"))
        self.assertEqual({"document": "input"}, configured.run("document", "input").data)
        self.assertIsInstance(original.run("document", "input").error, ValueError)

    def test_context_is_shared_by_injected_evidence_agent_and_tool(self):
        observed = []

        class EvidenceStub:
            def extract(self, run, prompt, stage, decode, *, attempts, model=None):
                observed.append((run.context.run_id, run.context.trace_id, run.context.task_id, stage))
                self.assertions.append(run.load_images())
                return decode(run.tools.call("fixture", run.uid), run.materials, run.contracts)

            def __init__(self):
                self.assertions = []

        task, evidence = fixture()
        expected = json.dumps(evidence, ensure_ascii=False)
        binder = EvidenceStub()
        policy = build_policy(RULES, CONFIG) | {"artifact_version": "offline"}
        tools = ToolRegistry().with_tool("fixture", lambda uid: expected).with_tool(
            "image_loader", lambda task, directory: ["stub"]
        )
        agents = default_agents().with_entry("evidence", binder)
        pipeline = AuditPipeline(policy, None, None, CONTRACTS, [], [], tools=tools, agents=agents, run_id="run-01")
        first = pipeline.audit(task, Path("/unused"))
        second = pipeline.audit(task | {"audit_unit_id": "second"}, Path("/unused"))
        self.assertEqual((first["label"], second["label"]), ("pass", "pass"))
        self.assertEqual([("run-01", first["trace_id"], task["audit_unit_id"], "b001_evidence"),
                          ("run-01", second["trace_id"], "second", "b001_evidence")], observed)
        self.assertEqual([["stub"], ["stub"]], binder.assertions)
        self.assertNotEqual(first["trace_id"], second["trace_id"])

    def test_freeze_rule_specs_and_adapt_internal_error_to_official_fields(self):
        policy = build_policy(RULES, CONFIG)
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "artifact"
            write_artifact(path, policy, DIGEST)
            saved = read_artifact(path, CONTRACTS, DIGEST)
        self.assertEqual(62, len(saved["rule_specs"]))
        self.assertEqual("packaging_certificate", saved["rule_specs"]["B001@3.1"]["execution_mode"])
        self.assertEqual(["front_weight", "back_weight"], saved["rule_specs"]["R041@3.0"]["evidence_requirements"])
        self.assertEqual(["first_page_material_number"], saved["rule_specs"]["R043@3.0"]["evidence_requirements"])
        self.assertEqual({"function": "_applicability_r018"}, saved["rule_specs"]["R018@3.0"]["applicability"])
        self.assertEqual(["package_main_views"], saved["rule_specs"]["R001@3.0"]["evidence_requirements"])
        self.assertEqual(["precheck", "rule_check"], saved["rule_specs"]["R059@3.0"]["decision_policy"])
        fields = decision_fields(Decision.failed("fixture_network_error"))
        self.assertEqual("fixture_network_error", fields["error_code"])
        self.assertEqual(("error", None, None), (fields["execution_status"], fields["label"], fields["applicability"]))


if __name__ == "__main__":
    unittest.main()
