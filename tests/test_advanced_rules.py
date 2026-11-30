"""用固定事实验证进阶规则和结构化分流。

覆盖半角符号、闰日、精确百分比、撤回优先级、表格配对、标签边界及补图身份。
额外经由真实审核流程检查规则选择、模型材料页转码和官方结果格式。
添加进阶规则时可复用现有 decision 辅助方法写通过、违规和未知场景。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from audit_agent.business_rules.advanced.catalog import RULES
from audit_agent.io.rule_artifacts import build_policy, read_artifact, write_artifact
from audit_agent.business_rules.evidence_schema import Fact, Source
from audit_agent.workflows.audit_pipeline import AuditPipeline
from audit_agent.business_rules.checks import FAIL, PASS, UNKNOWN
from test_packaging_certificate import CONFIG, CONTRACTS, DIGEST, RULES as OFFICIAL_RULES


class AdvancedRuleTests(unittest.TestCase):
    def decision(self, rule_id, values, metadata=None, review="2032-02-29", statuses=None):
        rule = RULES[rule_id + "@3.0"]
        statuses = statuses or {}
        task = {"metadata": metadata or {}, "review_date": review}
        facts = {name: Fact(name, statuses.get(name, "observed" if name in values else "unknown"),
                            values.get(name), (Source("front" if name == "front_weight" else "back", 1),))
                 for name in rule.fields}
        return rule.decide(task, facts).status

    def test_batch_leap_day_and_original_separator(self):
        for raw, expected in (("20320229-001", PASS), ("20310229-001", FAIL),
                              ("20320229-0012", FAIL), ("20320229－001", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R014", {"batch_number": raw}))
        self.assertEqual(UNKNOWN, self.decision("R014", {}))

    def test_exact_language_phrase_and_incomplete_view(self):
        for wording, complete, expected in ((["保持干燥", "Keep dry"], True, PASS),
                                             (["保持干燥", "Keep Dry"], True, FAIL),
                                             (["保持干燥", "Keep dryish"], True, FAIL),
                                             (["保持干燥"], False, UNKNOWN)):
            with self.subTest(wording=wording):
                self.assertEqual(expected, self.decision("R035", {"wording": wording, "wording_scan_complete": complete},
                                                          {"language_mode": "双语"}))

    def test_weight_preserves_exact_endpoint_and_view(self):
        for back, expected in (("0.7425 kg", PASS), ("0.742499 kg", FAIL), ("0 g", FAIL), ("0.75 kg", PASS)):
            with self.subTest(back=back):
                self.assertEqual(expected, self.decision("R041", {"front_weight": "750 g", "back_weight": back}))
        self.assertEqual(UNKNOWN, self.decision("R041", {"front_weight": "750 g"}))
        self.assertEqual(UNKNOWN, self.decision("R041", {"front_weight": "750 g", "back_weight": "750 g"},
                                                {"material_context": {"front": {"face_id": "back"}}}))

    def test_withdrawal_conflict_before_rejection_and_inclusive_period_end(self):
        facts = {"issued_date": "2032-01-01", "start_date": "2032-02-01", "end_date": "2032-02-29"}
        self.assertEqual(PASS, self.decision("R048", facts, {"withdrawal_date": "2032-03-01"}))
        self.assertEqual(FAIL, self.decision("R048", facts, {"withdrawal_date": "2032-02-29"}))
        self.assertEqual(UNKNOWN, self.decision("R048", facts, {"withdrawal_date": "2031-12-31"}))

    def test_main_and_compatible_are_distinct(self):
        values = {"main_model": "EDU-123", "compatible_models": ["EDU-456"]}
        self.assertEqual(PASS, self.decision("R010", values, {"declared_model": "edu 123"}))
        self.assertEqual(FAIL, self.decision("R010", values, {"declared_model": "EDU-456"}))
        del values["main_model"]
        self.assertEqual(UNKNOWN, self.decision("R010", values, {"declared_model": "EDU-456"}))

    def test_component_rows_match_by_id_and_keep_unreadable_state(self):
        declared = {"declared_components": [{"component_id": "X1", "model": "B-1"}, {"component_id": "X2", "model": "B-2"}]}
        for rows, expected in (
            ([["X2", "B-2", "observed"], ["X1", "B-1", "observed"]], PASS),
            ([["X1", "B-2", "observed"], ["X2", "B-1", "observed"]], FAIL),
            ([["X1", "B-1", "observed"]], FAIL),
            ([["X1", "B-1", "observed"], ["X2", None, "occluded"]], UNKNOWN),
        ):
            with self.subTest(rows=rows):
                self.assertEqual(expected, self.decision("R050", {"component_rows": rows,
                                                                 "table_scan_complete": True}, declared))

    def test_same_label_means_same_entity(self):
        facts = {"model_labels": ["label-a"], "label_scan_complete": True}
        self.assertEqual(PASS, self.decision("R021", facts | {"number_labels": ["label-a"]}))
        self.assertEqual(FAIL, self.decision("R021", facts | {"number_labels": ["label-b"]}))
        self.assertEqual(UNKNOWN, self.decision("R021", facts))

    def test_triangle_validates_count_and_position_separately(self):
        for count, inside, outcome in ((1, 1, PASS), (2, 1, FAIL), (1, 0, FAIL), (0, 0, FAIL)):
            self.assertEqual(outcome, self.decision("R026", {"triangle_closed": True, "solid_dots": count,
                                                            "inside_dots": inside}))
        self.assertEqual(FAIL, self.decision("R026", {"triangle_closed": True, "solid_dots": 1},
                                             statuses={"inside_dots": "absent"}))

    def test_supplement_compares_visible_anchors(self):
        facts = {"main_occluded": True, "main_anchors": [["材料编号", "QLAB-000012"]]}
        for anchors, expected in (([["材料编号", "QLAB-000012"]], PASS),
                                  ([["材料编号", "QLAB-000013"]], FAIL), ([], UNKNOWN)):
            self.assertEqual(expected, self.decision("R005", facts | {"supplement_views": [
                {"target_state": "clear", "anchors": anchors}]}))
        self.assertEqual(FAIL, self.decision("R005", facts | {"supplement_views": [
            {"target_state": "occluded", "anchors": [["材料编号", "QLAB-000012"]]}]}))
        self.assertEqual(PASS, self.decision("R005", {"main_occluded": False}))
        clear_target = {"main_anchors": [["型号", "EDU-753"]]}
        self.assertEqual(PASS, self.decision("R005", clear_target, {"target_field": "型号"},
                                             statuses={"main_occluded": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R005", clear_target, {"target_field": "材料编号"},
                                                statuses={"main_occluded": "absent"}))

    def test_missing_small_parameter_does_not_override_outer_package(self):
        self.assertEqual(PASS, self.decision("R060", {"outer_model": "EDU-753"}))
        self.assertEqual(UNKNOWN, self.decision("R060", {"tag_model": "EDU-753"},
                                                {"package_longest_edge_mm": 1}, statuses={"outer_model": "absent"}))
        self.assertEqual(FAIL, self.decision("R060", {}, statuses={"outer_model": "absent", "tag_model": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R060", {}, statuses={"outer_model": "occluded", "tag_model": "absent"}))

    def test_certificate_material_number_requires_observed_field(self):
        self.assertEqual(PASS, self.decision("R043", {"first_page_material_number": "QLAB-000001"}))
        self.assertEqual(FAIL, self.decision("R043", {}, statuses={"first_page_material_number": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R043", {}, statuses={"first_page_material_number": "occluded"}))

    def test_certificate_validity_is_inclusive_and_ordered(self):
        facts = {"start_date": "2032-02-01", "end_date": "2032-02-29"}
        self.assertEqual(PASS, self.decision("R044", facts, review="2032-02-29"))
        self.assertEqual(FAIL, self.decision("R044", facts, review="2032-03-01"))
        self.assertEqual(FAIL, self.decision("R044", {"start_date": "2032-03-01", "end_date": "2032-02-29"},
                                             review="2032-02-29"))
        self.assertEqual(FAIL, self.decision("R044", {"start_date": "2032-02-30", "end_date": "2032-02-29"},
                                             review="2032-02-29"))
        self.assertEqual(FAIL, self.decision("R044", {"start_date": "2032-02-30"},
                                             statuses={"end_date": "occluded"}, review="2032-02-29"))
        self.assertEqual(FAIL, self.decision("R044", {"start_date": "2032-02-01"},
                                             statuses={"end_date": "absent"}, review="2032-02-29"))
        self.assertEqual(UNKNOWN, self.decision("R044", {"start_date": "2032-02-01"},
                                                statuses={"end_date": "occluded"}, review="2032-02-29"))

    def test_certificate_covered_models_are_explicit(self):
        metadata = {"declared_model": "EDU-753"}
        self.assertEqual(PASS, self.decision("R045", {"covered_models": ["EDU-753", "EDU-268"]}, metadata))
        self.assertEqual(FAIL, self.decision("R045", {"covered_models": ["EDU-268"]}, metadata))
        self.assertEqual(FAIL, self.decision("R045", {"covered_models": ["EDU-753", "EDU-*"]}, metadata))
        self.assertEqual(FAIL, self.decision("R045", {"covered_models": ["EDU-753", "EDU-ALL"]}, metadata))
        self.assertEqual(FAIL, self.decision("R045", {"covered_models": ["全部型号"]}, metadata))
        self.assertEqual(PASS, self.decision("R045", {"covered_models": ["SMALL-1"]},
                                             {"declared_model": "SMALL-1"}))
        self.assertEqual(UNKNOWN, self.decision("R045", {"covered_models": ["EDU-753"]}, {}))
        self.assertEqual(UNKNOWN, self.decision("R045", {}, metadata,
                                                statuses={"covered_models": "unknown"}))
        self.assertEqual(FAIL, self.decision("R045", {}, metadata,
                                             statuses={"covered_models": "absent"}))

    def test_certificate_voided_marker_takes_priority(self):
        self.assertEqual(FAIL, self.decision("R046", {"voided": True}))
        self.assertEqual(PASS, self.decision("R046", {"voided": False}))
        self.assertEqual(PASS, self.decision("R046", {}, statuses={"voided": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R046", {}, statuses={"voided": "occluded"}))

    def test_certificate_version_must_match_exactly(self):
        metadata = {"required_document_version": "V2"}
        self.assertEqual(PASS, self.decision("R047", {"document_version": "V2"}, metadata))
        self.assertEqual(FAIL, self.decision("R047", {"document_version": "V3"}, metadata))
        self.assertEqual(UNKNOWN, self.decision("R047", {"document_version": "V2"}, {}))
        self.assertEqual(FAIL, self.decision("R047", {}, metadata,
                                             statuses={"document_version": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R047", {}, metadata,
                                                statuses={"document_version": "occluded"}))

    def test_new_certificate_rule_dispatches_through_artifact(self):
        policy = build_policy(OFFICIAL_RULES, CONFIG | {"advanced_structured_rules": ["R043@3.0"]})
        task = {"rule_id": "R043", "rule_version": "3.0", "audit_unit_id": "unit-r043", "sample_id": "sample",
                "review_date": "2032-02-29", "metadata": {},
                "materials": [{"material_id": "cert", "page_index": 4, "relative_path": "proof.png",
                               "role": "certificate_pages", "media_type": "image/png"}]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_artifact(root / "artifact", policy, DIGEST)
            policy = read_artifact(root / "artifact", CONTRACTS, DIGEST)
            (root / "proof.png").write_bytes(b"fixed offline image")
            client = Mock()
            client.chat.return_value = json.dumps({"first_page_material_number": {
                "status": "observed", "raw_value": "QLAB-000001", "sources": [{"page": 1}]}})
            traces = []
            output = AuditPipeline(policy, Mock(), client, CONTRACTS, [], traces).audit(task, root)
        self.assertEqual("pass", output["label"])
        self.assertEqual(("cert", 4), (output["evidence"][0]["material_id"], output["evidence"][0]["page_index"]))
        self.assertEqual("advanced_evidence", client.chat.call_args.kwargs["stage"])
        self.assertFalse(CONTRACTS.prediction_errors(output, task, policy["artifact_version"]))
        self.assertEqual("advanced_rule_engine", traces[-1]["stage"])

    def test_real_pipeline_dispatches_by_artifact_and_maps_material(self):
        policy = build_policy(OFFICIAL_RULES, CONFIG | {"advanced_structured_rules": ["R014@3.0"]})
        disabled = build_policy(OFFICIAL_RULES, CONFIG | {"advanced_structured_rules": []})
        self.assertEqual({"R014@3.0"}, policy["advanced_rules"].keys())
        self.assertNotIn("advanced_rules", disabled)
        task = {"rule_id": "R014", "rule_version": "3.0", "audit_unit_id": "unit", "sample_id": "sample",
                "review_date": "2032-02-29", "metadata": {},
                "materials": [{"material_id": "pack", "page_index": 5, "relative_path": "label.png",
                               "role": "package_photos", "media_type": "image/png"}]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_artifact(root / "artifact", policy, DIGEST)
            policy = read_artifact(root / "artifact", CONTRACTS, DIGEST)
            (root / "label.png").write_bytes(b"fixed offline image")
            client, traces = Mock(), []
            client.chat.return_value = json.dumps({"batch_number": {
                "status": "observed", "raw_value": "20320229-001",
                "sources": [{"page": 1, "bbox": [100, 200, 330, 400]}],
            }})
            output = AuditPipeline(policy, Mock(), client, CONTRACTS, [], traces).audit(task, root)
        client.chat.assert_called_once()
        self.assertEqual("advanced_evidence", client.chat.call_args.kwargs["stage"])
        self.assertEqual("pass", output["label"])
        self.assertEqual(("pack", 5), (output["evidence"][0]["material_id"], output["evidence"][0]["page_index"]))
        self.assertNotIn("bbox", output["evidence"][0])
        self.assertFalse(CONTRACTS.prediction_errors(output, task, policy["artifact_version"]))
        self.assertEqual("advanced_rule_engine", traces[-1]["stage"])
        self.assertEqual("20320229-001", traces[-1]["facts"]["batch_number"]["raw_value"])


if __name__ == "__main__":
    unittest.main()
