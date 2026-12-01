"""验证补齐的进阶规则、证据来源、阈值和无需调用模型的路径。"""

import base64
import json
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from audit_agent.business_rules.advanced.catalog import RULES, decode_facts
from audit_agent.business_rules.checks import FAIL, PASS, UNKNOWN
from audit_agent.business_rules.evidence_schema import Fact
from audit_agent.io.rule_artifacts import build_policy
from audit_agent.tools import ToolRegistry
from audit_agent.tools.visual_measurement import measure_fact_regions
from audit_agent.workflows.audit_pipeline import AuditPipeline
from test_packaging_certificate import CONFIG, CONTRACTS, RULES as OFFICIAL_RULES


def observed(value, *pages):
    return {"status": "observed", "raw_value": value, "sources": [{"page": p} for p in pages or (1,)]}


def absent(page=1):
    return {"status": "absent", "raw_value": None, "sources": [{"page": page}]}


def task(rule_id, metadata=None, roles=("package_photos",)):
    materials = [{"material_id": f"p{n}", "role": role, "relative_path": f"{n}.png",
                  "page_index": 1, "media_type": "image/png"} for n, role in enumerate(roles, 1)]
    return {"rule_id": rule_id, "rule_version": "3.0", "metadata": metadata or {}, "materials": materials,
            "audit_unit_id": f"{rule_id}-case", "sample_id": "fixture", "review_date": "2032-02-29"}


class RemainingAdvancedRuleTests(unittest.TestCase):
    def check(self, expected, audit, **evidence):
        rule = RULES[f"{audit['rule_id']}@3.0"]
        unknown = {"status": "unknown", "raw_value": None, "sources": []}
        reply = {name: evidence.get(name, unknown) for name in rule.fields}
        facts = decode_facts(json.dumps(reply), rule, audit["materials"], CONTRACTS)
        result = rule.decide(audit, facts)
        self.assertEqual(expected, result.status, (audit["rule_id"], result.detail))
        return result

    def test_main_view_edges_and_multiface_coverage(self):
        photo = {"material_context": {"p1": {"source_type": "photo", "face_id": "front"}}}
        for edge, expected in (("visible", PASS), ("cropped", FAIL), ("occluded", UNKNOWN)):
            self.check(expected, task("R001", photo),
                       package_main_views=observed([{"page": 1, "main": True, "edges": [edge, "visible", "visible", "visible"]}]))
        audit = task("R002", photo | {"required_faces": ["front", "side"]})
        for faces, complete, expected in ((["front", "side"], True, PASS), (["front"], True, FAIL),
                                          (["front"], False, UNKNOWN)):
            self.check(expected, audit, package_face_views=observed([{"page": 1, "faces": faces, "complete": complete}]))

    def test_printed_pages_and_source_roles(self):
        audit = task("R003", {"expected_page_count": 2}, ("certificate_pages", "certificate_pages"))
        for second, expected in ((2, PASS), (1, FAIL), (3, FAIL), (None, UNKNOWN)):
            self.check(expected, audit, printed_certificate_pages=observed(
                [{"page": 1, "printed_page": 1}, {"page": 2, "printed_page": second}], 1, 2))
        two_types = {"material_context": {"p1": {"source_type": "design"}, "p2": {"source_type": "photo"}}}
        audit = task("R006", two_types, ("package_photos", "package_photos"))
        for page, expected in ((1, FAIL), (2, PASS)):
            self.check(expected, audit, variable_identifier_rows=observed(
                [{"page": page, "field": "批次号", "value": "12"}], page),
                variable_photo_scan_complete=observed(True, 2))

    def test_tag_connection_fixed_mark_and_front_label(self):
        attached = {"page": 1, "tag_visible": True, "connector_visible": True,
                    "carrier_visible": True, "connected": True, "detached": False}
        for revised, expected in (({}, PASS), ({"connected": None}, UNKNOWN), ({"detached": True, "connected": False}, FAIL)):
            self.check(expected, task("R004"), tag_attachment_views=observed([attached | revised]))
        self.check(FAIL, task("R004", roles=("tag_photos",)), tag_attachment_views=absent())
        audit = task("R019", {"material_context": {"p1": {"face_id": "front"}}})
        for present, expected in ((True, PASS), (False, FAIL), (None, UNKNOWN)):
            self.check(expected, audit, front_model_label_views=observed([{"page": 1, "front": True, "main_label": present}]))
            body = task("R020", roles=("product_photos",))
            mark = observed("序列号") if present is True else absent() if present is False else None
            self.check(expected, body, **({"body_serial_mark": mark} if mark else {}))

    def test_carrier_limit_and_two_incomplete_alternatives(self):
        tags = observed([{"page": 1, "number_visible": True, "fixed": True}])
        for size, expected in ((79, PASS), (80, FAIL), (None, UNKNOWN)):
            self.check(expected, task("R022", {"package_longest_edge_mm": size}),
                       outer_package_number=absent(), fixed_number_tags=tags)
        tag = {"page": 1, "number_text": "PX-1", "number_absent": False,
               "attachment_path": "detached", "obstruction": None}
        another = tag | {"number_text": None, "number_absent": True, "attachment_path": "both_ends_visible"}
        self.check(FAIL, task("R057"), package_number=absent(), number_tags=observed([tag, another]),
                   number_carrier_scan_complete=observed(True))
        self.check(UNKNOWN, task("R057"), package_number=absent(),
                   number_tags=observed([tag | {"attachment_path": "occluded"}]), number_carrier_scan_complete=observed(True))
        self.check(UNKNOWN, task("R057"), package_number=absent(),
                   number_tags=observed([tag | {"attachment_path": "both_ends_visible", "obstruction": "固定件遮住"}]),
                   number_carrier_scan_complete=observed(True))
        self.check(PASS, task("R057"), package_number=observed("PX-1"))

    def test_cut_midline_and_symbol_order(self):
        label = {"page": 1, "paired": True, "model_box": [100, 200, 280, 290],
                 "number_box": [100, 340, 380, 410]}
        for x, expected in ((0.2, FAIL), (0.6, PASS), (0.1, PASS)):
            audit = task("R023", {"opening_cut_lines": [{"material_id": "p1", "start": [x, 0.19], "end": [x, 0.31]}]})
            self.check(expected, audit, cut_label_fields=observed([label]), cut_label_scan_complete=observed(True))
        regions = {"page": 1, "standard": True, "display_box": [50, 100, 550, 500], "mark_box": [100, 250, 150, 350]}
        self.check(PASS, task("R024"), display_center_regions=observed([regions]))
        self.check(FAIL, task("R024"), display_center_regions=observed([regions | {"mark_box": [100, 251, 150, 351]}]))
        self.check(UNKNOWN, task("R024", {"material_context": {"p1": {"is_standard_front_view": False}}}),
                   display_center_regions=observed([regions]))
        symbols = {"page": 1, "front": True, "both_present": True, "circle_box": [100, 120, 160, 180]}
        for x, expected in ((120, PASS), (100, FAIL), (80, FAIL)):
            self.check(expected, task("R027"), paired_symbol_boxes=observed(
                [symbols | {"square_box": [x, 200, x + 60, 260]}]))

    def test_circle_fill_color_and_star_count(self):
        for state, text, expected in (("closed_hollow", False, PASS), ("open", False, FAIL),
                                      ("closed_hollow", True, FAIL), ("solid", False, FAIL)):
            self.check(expected, task("R025"), circle_outline=observed(state), circle_inner_text=observed(text))
        declaration = task("R028", {"declared_color_version": "蓝版"})
        for color, observable, expected in (("蓝色", True, PASS), ("黄色", True, FAIL), ("蓝色", False, UNKNOWN)):
            self.check(expected, declaration, color_dot_views=observed(
                [{"page": 1, "colors": [color], "color_visible": observable, "complete": True}]))
        star = {"solid": True, "voided": False}
        for count, complete, expected in ((2, True, FAIL), (3, True, PASS), (3, False, UNKNOWN), (4, False, FAIL)):
            self.check(expected, task("R029"), front_star_views=observed(
                [{"page": 1, "front": True, "complete": complete, "stars": [star] * count + [star | {"voided": True}]}]))

    def test_ratio_exact_pixels(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow 未安装")
        for height, expected in ((60, PASS), (59, FAIL)):
            image = Image.new("RGB", (400, 400), "white")
            draw = ImageDraw.Draw(image)
            draw.rectangle((250, 120, 299, 119 + height), fill="blue")
            draw.rectangle((120, 120, 129, 159), fill="black")
            draw.rectangle((134, 122, 149, 156), fill="black")
            buffer = BytesIO()
            image.save(buffer, format="PNG")
            uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
            fact = {"mark_height_regions": Fact("mark_height_regions", "observed", (
                {"page": 1, "standard": True, "mark_box": [625, 300, 750, 450], "text_box": [300, 300, 375, 400]},
            ))}
            measured = measure_fact_regions(fact, {"mark_height_regions": ("mark_box", "text_box")}, [uri])
            result = RULES["R030@3.0"].decide(task("R030"), measured)
            self.assertEqual(expected, result.status)

    def test_cut_measurement_excludes_the_line_ink(self):
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            self.skipTest("Pillow 未安装")
        image = Image.new("RGB", (400, 200), "white")
        draw = ImageDraw.Draw(image)
        draw.text((65, 79), "MODEL-ABC123", fill="black")
        for y in range(75, 102, 5):
            draw.line((290, y, 290, y + 2), fill="red", width=2)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
        fact = Fact("lines", "observed", ({"page": 1, "text_box": [140, 350, 765, 520]},))
        measured = measure_fact_regions({"lines": fact}, {"lines": ("text_box",)}, [uri], text_regions={"lines"})
        box = measured["lines"].raw_value[0]["text_box"]
        self.assertIsNotNone(box)
        self.assertLess(box[2], 700)

    def test_three_way_number_and_numeric_range(self):
        pair = ("package_photos", "certificate_pages")
        audit = task("R049", {"declared_material_number": "Ａ-１"}, pair)
        self.check(PASS, audit, package_material_number=observed("A-1"), certificate_front_number=observed("A-1", 2))
        self.check(UNKNOWN, audit, package_material_number=observed("A-1"), certificate_front_number=observed("A-1", 1))
        self.check(FAIL, audit, package_material_number=observed("B-1"))
        for batch, expected in (("00012", PASS), ("13", PASS), ("11", FAIL), ("-12", FAIL)):
            self.check(expected, task("R051", roles=pair), package_batch_digits=observed(batch),
                       certificate_lower=observed("12", 2), certificate_upper=observed("13", 2))

    def test_pair_scoping_specification_and_appendix(self):
        pair = ("package_photos", "certificate_pages")
        for specification, expected in (("大号", PASS), ("小号", FAIL), (None, UNKNOWN)):
            records = [{"page": 2, "model": "T-07", "specification": specification},
                       {"page": 2, "model": "T-09", "specification": "大号"}]
            self.check(expected, task("R052", {"declared_model": "t07"}, pair), package_specification=observed("大号"),
                       model_spec_rows=observed(records, 2), model_spec_scan_complete=observed(True, 2))
        for serial, expected in (("F-9", PASS), ("F-8", FAIL)):
            self.check(expected, task("R053", roles=pair), package_anchor_model=observed("T-1"),
                       appendix_anchor_model=observed("t 1", 2), package_anchor_number=observed("F-9"),
                       appendix_anchor_number=observed(serial, 2))

    def test_certificate_conflict_filters_void_records(self):
        audit = task("R054", roles=("certificate_pages", "certificate_pages"))
        first = {"page": 1, "contact": "联系方 A", "document": "D1", "voided": False, "number": "NK"}
        second = first | {"page": 2, "contact": "联系方 B", "document": "D2"}
        for row, expected in ((second, UNKNOWN), (second | {"voided": True}, PASS),
                              (second | {"contact": "联系方 A"}, PASS)):
            self.check(expected, audit, certificate_identity_rows=observed([first, row], 1, 2),
                       certificate_identity_scan_complete=observed(True, 1, 2))

    def test_warning_content_list_and_production_prefix(self):
        for word, expected in (("充电前阅读说明", PASS), ("使用前阅读说明", FAIL)):
            self.check(expected, task("R055"), charging_warning_text=observed(word), package_warning_scan_complete=observed(True))
        for items, expected in ((["电源线"], PASS), ([], FAIL), (None, UNKNOWN)):
            self.check(expected, task("R056"), contents_sections=observed([{"page": 1, "heading": "内含物", "items": items}]),
                       contents_scan_complete=observed(True))
        for produced, text, expected in (("2025-12-31", "OLD-X", PASS), ("2026-01-01", "OLD-X", FAIL),
                                         ("2026-01-01", "new-X", FAIL), ("2026-01-01", "NEW-X", PASS)):
            self.check(expected, task("R058", {"production_date": produced}), production_model_text=observed(text))
        self.check(PASS, task("R059", {"category": "练习盒", "declared_color_name": "红色"}),
                   front_hollow_circle=observed(True))

    def test_prechecks_go_through_protocol_without_model(self):
        chat = Mock(side_effect=AssertionError("unexpected API request"))
        tools = ToolRegistry().with_tool("chat", chat)
        record = build_policy(OFFICIAL_RULES, CONFIG) | {"artifact_version": "fixture"}
        for audit, expected in (
            (task("R056", {"declared_quantity": True}), ("ambiguous", "unknown")),
            (task("R056", {"declared_quantity": 1}), ("pass", "not_applicable")),
            (task("R055", {"category": "挂钟"}), ("pass", "not_applicable")),
            (task("R059", {"category": "练习盒", "declared_color_name": "蓝色"}), ("ambiguous", "applicable")),
            (task("R019", {"material_context": {"p1": {"face_id": "back"}}}), ("ambiguous", "applicable")),
            (task("R001", {"has_outer_package": True}, ()), ("reject", "applicable")),
        ):
            with self.subTest(rule=audit["rule_id"], metadata=audit["metadata"]):
                result = AuditPipeline(record, None, None, CONTRACTS, [], [], tools=tools).audit(audit, Path("/unused"))
                self.assertEqual(expected, (result["label"], result["applicability"]))
        chat.assert_not_called()

    def test_page_record_must_be_bound_to_its_citation(self):
        audit = task("R003", {"expected_page_count": 2}, ("certificate_pages", "certificate_pages"))
        data = {"printed_certificate_pages": observed([{"page": 2, "printed_page": 2}], 1)}
        with self.assertRaisesRegex(ValueError, "invalid_advanced_record_page"):
            decode_facts(json.dumps(data), RULES["R003@3.0"], audit["materials"], CONTRACTS)
