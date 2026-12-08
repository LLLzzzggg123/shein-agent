"""策略加载、规则族登记和 CLI 调试开关的回归验证。"""

import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from audit_agent.business_rules.advanced.catalog import RULES as ADVANCED_RULES
from audit_agent.business_rules.audit_policy import AdvancedRule, AuditPolicy, DirectRule, PackagingRule
from audit_agent.io.rule_artifacts import build_policy
from audit_agent.workflows.audit_pipeline import AuditPipeline

from test_packaging_certificate import CONFIG, CONTRACTS, PACK, ROOT, RULES


class PolicyBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.record = build_policy(RULES, CONFIG) | {"artifact_version": "test"}

    def test_each_rule_version_has_one_typed_route(self):
        policy = AuditPolicy.from_record(self.record)
        self.assertEqual(62, len(policy.rules))
        self.assertIsInstance(policy.rules["B001@3.0"], PackagingRule)
        self.assertIsInstance(policy.rules["R041@3.0"], AdvancedRule)
        self.assertIsInstance(policy.rules["R001@3.0"], AdvancedRule)
        self.record = build_policy(RULES, CONFIG | {"advanced_structured_rules": ["R041@3.0"]}) | {
            "artifact_version": "test"
        }
        policy = AuditPolicy.from_record(self.record)
        self.assertIsInstance(policy.rules["R001@3.0"], DirectRule)
        self.assertFalse(policy.rules["R001@3.0"].precompiled)
        self.record["rule_plans"] = {}
        self.record["rule_plan_failures"] = {"R001@3.0": "model_failed"}
        rule = AuditPolicy.from_record(self.record).rules["R001@3.0"]
        self.assertTrue(rule.precompiled)
        self.assertEqual("model_failed", rule.plan_failure)

    def test_missing_rulespec_rejected_before_pipeline_can_route(self):
        self.record["rule_specs"].pop("R041@3.0")
        with self.assertRaisesRegex(ValueError, "RuleSpec|rule_specs"):
            AuditPipeline(self.record, None, None, CONTRACTS, [], [])

    def test_rejects_conflicting_routes_and_malformed_prompts(self):
        for mutate, expected in (
            (lambda data: data["rule_specs"]["R041@3.0"].update(execution_mode="packaging_certificate"), "执行路线"),
            (lambda data: data["structured_rules"].update({"R041@3.0": {}}), "两个结构化实现"),
            (lambda data: data["prompts"].update(image=42), "prompts.image"),
            (lambda data: data.update(rule_plans={"R041@3.0": {}}), "直接审核规则"),
        ):
            with self.subTest(expected=expected):
                record = copy.deepcopy(self.record)
                mutate(record)
                with self.assertRaisesRegex(ValueError, expected):
                    AuditPolicy.from_record(record)

    def test_advanced_rules_are_in_their_official_families(self):
        family_rows = CONTRACTS.read_rows(PACK / "01_规则包" / "进阶规则60条.jsonl", False)
        rule_families = {f"{row['rule_id']}@{row['version']}": row["rule_family_id"] for row in family_rows}
        self.assertEqual(set(rule_families), set(ADVANCED_RULES))
        for key, rule in ADVANCED_RULES.items():
            module = rule.decide.__module__.split(".")[-1]
            self.assertTrue(module.startswith(rule_families[key].lower() + "_"), (key, module))

    def test_debug_displays_traceback_before_or_after_command(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            base = [sys.executable, "-m", "audit_agent"]
            flags = ["--rules", str(folder / "rules.jsonl"), "--config", str(folder / "missing.json"),
                     "--out", str(folder / "out")]
            for arguments, debug in ((["build"], False), (["--debug", "build"], True),
                                     (["build", "--debug"], True)):
                with self.subTest(arguments=arguments):
                    result = subprocess.run([*base, *arguments, *flags], cwd=ROOT, capture_output=True, text=True)
                    self.assertEqual(1, result.returncode)
                    self.assertEqual(debug, "Traceback (most recent call last)" in result.stderr)
                    if debug:
                        self.assertIn("FileNotFoundError", result.stderr)
                    else:
                        self.assertIn("审核 Agent 执行失败", result.stderr)


if __name__ == "__main__":
    unittest.main()
