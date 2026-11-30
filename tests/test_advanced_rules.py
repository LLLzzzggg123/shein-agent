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
from audit_agent.business_rules.checks import FAIL, NOT_APPLICABLE, PASS, UNKNOWN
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

    def test_f02_model_identity_and_similar_characters(self):
        self.assertEqual(PASS, self.decision("R007", {"package_model": "EDU-753"},
                                             {"declared_model": "edu 753"}))
        self.assertEqual(FAIL, self.decision("R007", {"package_model": "EDU-754"},
                                             {"declared_model": "EDU-753"}))
        self.assertEqual(FAIL, self.decision("R007", {}, {"declared_model": "EDU-753"},
                                             statuses={"package_model": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R007", {}, {"declared_model": "EDU-753"},
                                                statuses={"package_model": "occluded"}))
        self.assertEqual(UNKNOWN, self.decision("R007", {"package_model": "EDU-753"}, {}))
        self.assertEqual(PASS, self.decision("R012", {"package_model": "EDU-753"},
                                             {"declared_model": "EDU-753"}))
        self.assertEqual(FAIL, self.decision("R012", {"package_model": "EDU-75O"},
                                             {"declared_model": "EDU-750"}))
        self.assertEqual(FAIL, self.decision("R012", {"package_model": "EDU-75I"},
                                             {"declared_model": "EDU-751"}))

    def test_f02_component_set_ignores_duplicates(self):
        metadata = {"declared_component_models": ["EDU-753", "EDU-268"]}
        self.assertEqual(PASS, self.decision("R008", {
            "package_component_models": ["EDU-268", "EDU-753", "EDU-268"]}, metadata))
        self.assertEqual(FAIL, self.decision("R008", {
            "package_component_models": ["EDU-753"]}, metadata))
        self.assertEqual(FAIL, self.decision("R008", {
            "package_component_models": ["EDU-753", "EDU-999"]}, metadata))
        self.assertEqual(FAIL, self.decision("R008", {}, metadata,
                                             statuses={"package_component_models": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R008", {}, metadata,
                                                statuses={"package_component_models": "occluded"}))
        self.assertEqual(UNKNOWN, self.decision("R008", {
            "package_component_models": ["EDU-753"]}, {}))

    def test_f02_serial_uniqueness_and_old_model_mapping(self):
        quantity = {"declared_quantity": 2}
        self.assertEqual(PASS, self.decision("R009", {
            "serial_numbers": ["A-1", "A-2"], "serial_scan_complete": True}, quantity))
        self.assertEqual(FAIL, self.decision("R009", {
            "serial_numbers": ["A-1", "A-1"], "serial_scan_complete": True}, quantity))
        self.assertEqual(FAIL, self.decision("R009", {
            "serial_numbers": ["A-1"], "serial_scan_complete": True}, quantity))
        self.assertEqual(UNKNOWN, self.decision("R009", {
            "serial_numbers": ["A-1", "A-2"], "serial_scan_complete": False}, quantity))
        self.assertEqual(FAIL, self.decision("R009", {"serial_scan_complete": True}, quantity,
                                             statuses={"serial_numbers": "absent"}))
        self.assertEqual("not_applicable", RULES["R009@3.0"].applicability(
            {"metadata": {"scenario": {"independent_sale": False}}})[0])
        self.assertEqual("unknown", RULES["R009@3.0"].applicability({"metadata": {}})[0])

        metadata = {"old_model": "OLD-100", "declared_model": "EDU-753"}
        self.assertEqual(PASS, self.decision("R011", {
            "proof_models": ["OLD-100", "EDU-753"], "replacement_explicit": True,
            "proof_scan_complete": True}, metadata))
        self.assertEqual(FAIL, self.decision("R011", {
            "proof_models": ["OLD-100", "EDU-753"], "replacement_explicit": False,
            "proof_scan_complete": True}, metadata))
        self.assertEqual(FAIL, self.decision("R011", {
            "proof_models": ["OLD-100"], "replacement_explicit": True,
            "proof_scan_complete": True}, metadata))
        self.assertEqual(UNKNOWN, self.decision("R011", {
            "proof_models": ["OLD-100", "EDU-753"], "replacement_explicit": True,
            "proof_scan_complete": False}, metadata))
        self.assertEqual("applicable", RULES["R011@3.0"].applicability(
            {"metadata": metadata})[0])
        self.assertEqual("unknown", RULES["R011@3.0"].applicability({"metadata": {}})[0])

    def test_f03_text_and_address_formats(self):
        for raw, expected in (("QLAB-753826", PASS), ("qlab-753826", FAIL),
                              ("QLAB-75382", FAIL), ("QLAB-7538267", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R013", {"material_number": raw}))
        self.assertEqual(FAIL, self.decision("R013", {}, statuses={"material_number": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R013", {}, statuses={"material_number": "occluded"}))

        for raw, expected in (("12件", PASS), ("01件", PASS), ("0件", FAIL),
                              ("-1件", FAIL), ("1.5件", FAIL), ("一套", FAIL), ("12 件", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R015", {"piece_count": raw}))
        self.assertEqual(FAIL, self.decision("R015", {}, statuses={"piece_count": "absent"}))

        for raw, expected in (("https://support.example.com", PASS),
                              ("https://support.example.com/path?x=1", PASS),
                              ("http://support.example.com", FAIL), ("https://", FAIL),
                              ("https:///path", FAIL), ("二维码", FAIL),
                              ("https://exa mple.com", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R016", {"support_address": raw}))
        self.assertEqual(FAIL, self.decision("R016", {}, statuses={"support_address": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R016", {}, statuses={"support_address": "occluded"}))

    def test_f03_date_interval_and_bilingual_fields(self):
        self.assertEqual(PASS, self.decision("R017", {
            "start_date": "2032-02-01", "end_date": "2032-02-29"}))
        self.assertEqual(FAIL, self.decision("R017", {
            "start_date": "2032-03-01", "end_date": "2032-02-29"}))
        self.assertEqual(FAIL, self.decision("R017", {"start_date": "2032-02-30", "end_date": "2032-02-29"}))
        self.assertEqual(FAIL, self.decision("R017", {"start_date": "2032-02-01"},
                                             statuses={"end_date": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R017", {"start_date": "2032-02-01"},
                                                statuses={"end_date": "occluded"}))
        self.assertEqual(NOT_APPLICABLE, self.decision("R017", {}, statuses={
            "start_date": "absent", "end_date": "absent"}))

        metadata = {"language_mode": "双语"}
        self.assertEqual(PASS, self.decision("R018", {
            "product_name_zh": "练习灯", "product_name_en": "Practice Lamp"}, metadata))
        self.assertEqual(FAIL, self.decision("R018", {"product_name_zh": "练习灯"}, metadata,
                                             statuses={"product_name_en": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R018", {"product_name_zh": "练习灯"}, metadata,
                                                statuses={"product_name_en": "occluded"}))
        self.assertEqual("not_applicable", RULES["R018@3.0"].applicability(
            {"metadata": {"language_mode": "中文"}})[0])
        self.assertEqual("unknown", RULES["R018@3.0"].applicability({"metadata": {}})[0])

    def test_f06_warning_and_instruction_rules(self):
        self.assertEqual(PASS, self.decision("R031", {
            "warning_text": ["仅供", "练习使用"], "warning_scan_complete": True}))
        self.assertEqual(PASS, self.decision("R031", {
            "warning_text": ["仅供练习使 用"], "warning_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R031", {
            "warning_text": ["练习用"], "warning_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R031", {"warning_scan_complete": True},
                                             statuses={"warning_text": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R031", {
            "warning_text": ["仅供练习使用"], "warning_scan_complete": False}))

        self.assertEqual(FAIL, self.decision("R032", {
            "indoor_claim": True, "outdoor_claim": True, "claim_scan_complete": True}))
        self.assertEqual(PASS, self.decision("R032", {
            "indoor_claim": True, "outdoor_claim": False, "claim_scan_complete": True}))
        self.assertEqual(NOT_APPLICABLE, self.decision("R032", {"claim_scan_complete": True},
                                                       statuses={"indoor_claim": "absent",
                                                                 "outdoor_claim": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R032", {"claim_scan_complete": True},
                                                statuses={"indoor_claim": "occluded",
                                                          "outdoor_claim": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R032", {
            "indoor_claim": True, "outdoor_claim": False, "claim_scan_complete": False}))

        steps = ["1 连接底座", "2 固定主体", "3 检查连接"]
        self.assertEqual(PASS, self.decision("R033", {
            "assembly_steps": steps, "assembly_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R033", {
            "assembly_steps": [steps[1], steps[0], steps[2]], "assembly_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R033", {
            "assembly_steps": steps[:2], "assembly_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R033", {
            "assembly_steps": [steps[0], steps[1], steps[2], steps[1]],
            "assembly_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R033", {"assembly_scan_complete": True},
                                             statuses={"assembly_steps": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R033", {
            "assembly_steps": steps, "assembly_scan_complete": False}))

        metadata = {"scenario": {"can_disassemble_in_storage": True}}
        self.assertEqual(PASS, self.decision("R034", {
            "instruction_text": ["使用时不可拆卸", "收纳时可拆卸"],
            "instruction_scan_complete": True}, metadata))
        self.assertEqual(FAIL, self.decision("R034", {
            "instruction_text": ["使用时不可拆卸"], "instruction_scan_complete": True}, metadata))
        self.assertEqual(FAIL, self.decision("R034", {
            "instruction_text": ["使用时拆卸", "收纳时不可拆卸"],
            "instruction_scan_complete": True}, metadata))
        self.assertEqual(UNKNOWN, self.decision("R034", {
            "instruction_text": ["使用时不可拆卸", "收纳时可拆卸"],
            "instruction_scan_complete": False}, metadata))
        self.assertEqual("not_applicable", RULES["R034@3.0"].applicability(
            {"metadata": {"scenario": {"can_disassemble_in_storage": False}}})[0])

        self.assertEqual(PASS, self.decision("R036", {
            "upright_text": ["请勿倒置"], "upright_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R036", {
            "upright_text": ["请倒置"], "upright_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R036", {
            "upright_text": ["倒置"], "upright_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R036", {"upright_scan_complete": True},
                                             statuses={"upright_text": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R036", {
            "upright_text": ["请勿倒置"], "upright_scan_complete": False}))

    def test_f07_capacity_height_weights_and_percentages(self):
        capacity = {"declared_capacity_ml": 1000}
        for raw, expected in (("1 L", PASS), ("1000 mL", PASS), ("1.0 L", PASS),
                              ("999 mL", FAIL), ("1 kg", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R037", {"capacity_text": raw}, capacity))
        self.assertEqual(FAIL, self.decision("R037", {}, capacity,
                                             statuses={"capacity_text": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R037", {}, {},
                                                statuses={"capacity_text": "unknown"}))

        self.assertEqual(PASS, self.decision("R038", {
            "net_weight": "750 g", "gross_weight": "0.8 kg"}))
        self.assertEqual(FAIL, self.decision("R038", {
            "net_weight": "0.9 kg", "gross_weight": "0.8 kg"}))
        self.assertEqual(FAIL, self.decision("R038", {
            "net_weight": "0 g", "gross_weight": "0.8 kg"}))
        self.assertEqual(FAIL, self.decision("R038", {
            "net_weight": "750 mg", "gross_weight": "0.8 kg"}))
        self.assertEqual(FAIL, self.decision("R038", {"gross_weight": "0.8 kg"},
                                             statuses={"net_weight": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R038", {"gross_weight": "0.8 kg"},
                                                statuses={"net_weight": "occluded"}))

        height = {"declared_height_cm": 60}
        for raw, expected in (("50-70 cm", PASS), ("500-700 mm", PASS),
                              ("50cm - 70cm", PASS), ("61-70 cm", FAIL),
                              ("70-50 cm", FAIL), ("50-70", FAIL)):
            with self.subTest(raw=raw):
                self.assertEqual(expected, self.decision("R039", {"height_range": raw}, height))
        self.assertEqual(FAIL, self.decision("R039", {}, height,
                                             statuses={"height_range": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R039", {"height_range": "50-70 cm"}, {}))

        self.assertEqual(PASS, self.decision("R040", {
            "filler_percentages": [30, 30, 40], "filler_scan_complete": True}))
        for values in ([30, 30, 30], [30, 40], [-1, 50, 51], [30, 30, 41]):
            with self.subTest(values=values):
                self.assertEqual(FAIL, self.decision("R040", {
                    "filler_percentages": values, "filler_scan_complete": True}))
        self.assertEqual(FAIL, self.decision("R040", {"filler_scan_complete": True},
                                             statuses={"filler_percentages": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R040", {
            "filler_percentages": [30, 30, 40], "filler_scan_complete": False}))

    def test_f07_production_window(self):
        metadata = {"scenario": {"is_practice_box": True}, "production_date": "2032-02-01"}
        self.assertEqual(PASS, self.decision("R042", {}, metadata, review="2032-03-02"))
        self.assertEqual(FAIL, self.decision("R042", {}, metadata, review="2032-03-03"))
        self.assertEqual(FAIL, self.decision("R042", {}, metadata, review="2032-01-31"))
        self.assertEqual(PASS, self.decision("R042", {"production_date": "2032-02-01"},
                                             {"scenario": {"is_practice_box": True}},
                                             review="2032-03-02"))
        self.assertEqual(FAIL, self.decision("R042", {"production_date": "2032-02-30"},
                                             {"scenario": {"is_practice_box": True}},
                                             review="2032-03-02"))
        self.assertEqual(FAIL, self.decision("R042", {}, {"scenario": {"is_practice_box": True}},
                                             statuses={"production_date": "absent"}))
        self.assertEqual(UNKNOWN, self.decision("R042", {}, {"scenario": {"is_practice_box": True}}))
        self.assertEqual("not_applicable", RULES["R042@3.0"].applicability(
            {"metadata": {"scenario": {"is_practice_box": False}}})[0])

    def test_pre_applicability_skips_evidence_call(self):
        policy = build_policy(OFFICIAL_RULES, CONFIG | {"advanced_structured_rules": ["R018@3.0"]})
        task = {"rule_id": "R018", "rule_version": "3.0", "audit_unit_id": "unit-r018",
                "sample_id": "sample-r018", "review_date": "2032-02-29",
                "metadata": {"language_mode": "中文"}, "materials": []}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_artifact(root / "artifact", policy, DIGEST)
            policy = read_artifact(root / "artifact", CONTRACTS, DIGEST)
            client = Mock()
            output = AuditPipeline(policy, Mock(), client, CONTRACTS, [], []).audit(task, root)
        client.chat.assert_not_called()
        self.assertEqual(("pass", "not_applicable"), (output["label"], output["applicability"]))
        self.assertEqual("rule_not_applicable", output["reason_code"])
        self.assertEqual([], output["evidence"])

    def test_post_evidence_not_applicable(self):
        policy = build_policy(OFFICIAL_RULES, CONFIG | {"advanced_structured_rules": ["R017@3.0"]})
        task = {"rule_id": "R017", "rule_version": "3.0", "audit_unit_id": "unit-r017",
                "sample_id": "sample-r017", "review_date": "2032-02-29", "metadata": {},
                "materials": [{"material_id": "pack", "page_index": 3, "relative_path": "label.png",
                               "role": "package_photos", "media_type": "image/png"}]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_artifact(root / "artifact", policy, DIGEST)
            policy = read_artifact(root / "artifact", CONTRACTS, DIGEST)
            (root / "label.png").write_bytes(b"fixed offline image")
            client = Mock()
            client.chat.return_value = json.dumps({
                "start_date": {"status": "absent", "raw_value": None, "sources": [{"page": 1}]},
                "end_date": {"status": "absent", "raw_value": None, "sources": [{"page": 1}]},
            })
            output = AuditPipeline(policy, Mock(), client, CONTRACTS, [], []).audit(task, root)
        client.chat.assert_called_once()
        self.assertEqual(("pass", "not_applicable"), (output["label"], output["applicability"]))
        self.assertEqual([], output["evidence"])
        self.assertFalse(CONTRACTS.prediction_errors(output, task, policy["artifact_version"]))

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
