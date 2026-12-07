"""校验视觉关系变体的构建开关、取证调用和本地判断。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from audit_agent.business_rules.advanced.catalog import VISUAL_RULES
from audit_agent.io.rule_artifacts import build_policy, load_audit_artifact, write_artifact
from audit_agent.tools import ToolRegistry
from audit_agent.workflows.audit_pipeline import AuditPipeline
from test_packaging_certificate import CONFIG, CONTRACTS, DIGEST, RULES
from test_remaining_advanced_rules import observed, task


class VisualRelationshipTests(unittest.TestCase):
    def test_build_freezes_visual_variant_and_keeps_other_routes(self):
        ordinary = build_policy(RULES, CONFIG)
        candidate = build_policy(RULES, CONFIG | {"advanced_visual_relation_rules": "all"})
        affected = {key for key, value in candidate["advanced_rules"].items()
                    if value != ordinary["advanced_rules"][key]}
        self.assertEqual(set(VISUAL_RULES), affected)
        self.assertEqual(12, len(affected))
        self.assertEqual(60, len(candidate["advanced_rules"]))
        self.assertEqual(ordinary["structured_rules"], candidate["structured_rules"])
        self.assertEqual(["judge_r005"], candidate["rule_specs"]["R005@3.0"]["checks"])
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "artifact"
            write_artifact(out, candidate, DIGEST)
            _, policy = load_audit_artifact(out, CONTRACTS, DIGEST)
        self.assertEqual("visual_relation", policy.rules["R005@3.0"].variant)
        self.assertEqual("facts", policy.rules["R030@3.0"].variant)

    def test_can_select_one_variant_and_rejects_an_inactive_route(self):
        only = build_policy(RULES, CONFIG | {"advanced_visual_relation_rules": ["R005@3.0"]})
        self.assertEqual({"R005@3.0"}, {key for key, record in only["advanced_rules"].items()
                                      if record.get("variant") == "visual_relation"})
        with self.assertRaisesRegex(ValueError, "advanced_visual_relation_rules"):
            build_policy(RULES, CONFIG | {"advanced_structured_rules": [], "advanced_visual_relation_rules": ["R005@3.0"]})

    def test_visual_r005_relationship_is_used_with_local_coverage(self):
        settings = CONFIG | {"advanced_visual_relation_rules": "all"}
        policy = build_policy(RULES, settings) | {"artifact_version": "fixture"}
        audit = task("R005", {"target_field": "型号"}, ("package_photos", "package_photos"))
        for page, state, expected in ((2, "same_clear", "pass"), (2, "unclear", "ambiguous"),
                                      (2, "different", "reject"), (1, "same_clear", "ambiguous")):
            reply = {"main_target_visibility": observed("occluded"),
                     "supplement_relationships": observed(
                         [{"page": page, "state": state, "cue": "补图字段与主图锚点的关系"}], page)}
            chat = Mock(return_value=json.dumps(reply, ensure_ascii=False))
            tools = ToolRegistry().with_tool("chat", chat).with_tool("image_loader", lambda *_: ["im1", "im2"])
            events, traces = [], []
            result = AuditPipeline(policy, None, None, CONTRACTS, events, traces, tools=tools).audit(audit, Path("."))
            self.assertEqual(expected, result["label"])
            self.assertEqual("advanced_visual_relation", chat.call_args.kwargs["stage"])
            self.assertEqual("advanced_rule_engine", traces[-1]["stage"])
            self.assertEqual([], CONTRACTS.prediction_errors(result, audit, "fixture"))

    def test_visual_variant_keeps_applicability_gate(self):
        settings = CONFIG | {"advanced_visual_relation_rules": "all"}
        policy = build_policy(RULES, settings) | {"artifact_version": "fixture"}
        audit = task("R025", {"declared_mark_type": "方标"})
        chat = Mock()
        tools = ToolRegistry().with_tool("chat", chat)
        result = AuditPipeline(policy, None, None, CONTRACTS, [], [], tools=tools).audit(audit, Path("."))
        self.assertEqual(("pass", "not_applicable"), (result["label"], result["applicability"]))
        chat.assert_not_called()
