"""验证 B001 双版本判定、取证和构建的稳定性。

固定证据在两个版本间切换，检查 80／100 mm 边界、附签连接、证件匹配及冲突优先级。
覆盖来源页映射、执行异常、规则产物哈希和 CLI 端到端输出。
本文件的 fixture 和官方测试工具配置可供其他 Agent 测试复用。
"""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from audit_agent.config import pack_root
from audit_agent.io.rule_artifacts import build_policy, compile_plans, read_artifact, write_artifact
from audit_agent.cli import main
from audit_agent.business_rules.evidence_schema import B001Evidence, decode_b001_evidence
from audit_agent.workflows.audit_pipeline import AuditPipeline
from audit_agent.contracts.official_protocol import load_official_tool
from audit_agent.business_rules.packaging_certificate import decide_b001


ROOT = Path(__file__).resolve().parent.parent
PACK = pack_root()
TOOLS = PACK / "02_协议与评分" / "校验工具"
DEMO = PACK / "04_最小对接样例"
CONTRACTS = load_official_tool(TOOLS, "contracts")
DIGEST = load_official_tool(TOOLS, "artifact_hash").path_digest
RULES = CONTRACTS.read_rows(DEMO / "rules.jsonl", False)
CONFIG = CONTRACTS.strict_loads((DEMO / "config.json").read_text(encoding="utf-8"))


def fact(value=None, page=1, status="observed", **coordinates):
    return {"status": status, "raw_value": value, "sources": [{"page": page, **coordinates}]}


def fixture():
    materials = [
        {"material_id": "package", "relative_path": "package.png", "role": "package_photos",
         "media_type": "image/png", "page_index": 1},
        {"material_id": "certificate", "relative_path": "proof.png", "role": "certificate_pages",
         "media_type": "image/png", "page_index": 4},
    ]
    task = {
        "audit_unit_id": "test-unit", "sample_id": "test", "rule_id": "B001", "rule_version": "3.0",
        "review_date": "2028-02-29", "materials": materials,
        "metadata": {"market": "Q", "category": "桌面灯", "power_mode": "可充电",
                     "package_longest_edge_mm": 90, "declared_model": "Ａｂ－１２"},
    }
    label = {"voided": fact(False), "model": fact("ab 12", bbox=[0.1, 0.2, 0.3, 0.4]),
             "material_number": fact("QLAB-000012"), "carrier": fact("outer_package"),
             "connected": fact(status="not_inspected")}
    cert = {"voided": fact(False, 2), "material_number": fact("QLAB-000012", 2),
            "covered_models": fact(["QQ", "Ab-12"], 2), "start_date": fact("2028-02-01", 2),
            "end_date": fact("2028-02-29", 2, bbox=[0.1, 0.5, 0.4, 0.8])}
    evidence = {"package_photo": fact(True), "label_scan": fact(True), "certificate_scan": fact(True, 2),
                "labels": [label], "certificates": [cert]}
    return task, evidence


class B001Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = build_policy(RULES, CONFIG)

    def setUp(self):
        self.task, self.facts = fixture()
        self.label = self.facts["labels"][0]
        self.cert = self.facts["certificates"][0]

    def result(self):
        sop = self.policy["structured_rules"]["B001@" + self.task["rule_version"]]["sop"]
        if self.task["materials"]:
            evidence = decode_b001_evidence(json.dumps(self.facts), self.task["materials"], CONTRACTS)
        else:
            evidence = B001Evidence.empty()
        result, checks = decide_b001(self.task, sop, evidence)
        row = {key: self.task[key] for key in ("audit_unit_id", "rule_id", "rule_version")}
        row.update(result, artifact_version="test", trace_id="test", latency_ms=0, cost_units=None)
        self.assertEqual([], CONTRACTS.prediction_errors(row, self.task, "test"))
        return row, checks

    def test_same_evidence_at_both_version_boundaries(self):
        self.label.update(carrier=fact("tag"), connected=fact(True))
        for mm, v30, v31 in ((79, "pass", "pass"), (80, "pass", "reject"), (90, "pass", "reject"),
                             (99, "pass", "reject"), (100, "reject", "reject")):
            self.task["metadata"]["package_longest_edge_mm"] = mm
            for version, expected in (("3.0", v30), ("3.1", v31)):
                with self.subTest(mm=mm, version=version):
                    self.task["rule_version"] = version
                    row, checks = self.result()
                    self.assertEqual(expected, row["label"])
                    self.assertTrue(any(c["clause_id"] == "2" for c in checks))
                    if expected == "reject":
                        self.assertIn("附签不能替代", row["reason"])

    def test_unknown_connection_and_unknown_size(self):
        self.label.update(carrier=fact("tag"), connected=fact(status="occluded"))
        self.assertEqual("ambiguous", self.result()[0]["label"])
        self.task["metadata"].pop("package_longest_edge_mm")
        self.label["connected"] = fact(True)
        row, _ = self.result()
        self.assertEqual(("applicable", "ambiguous"), (row["applicability"], row["label"]))
        self.label["connected"] = fact(False)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_metadata_false_short_circuits_unknown(self):
        self.task["metadata"].pop("market")
        row, _ = self.result()
        self.assertEqual(("unknown", "ambiguous", []), (row["applicability"], row["label"], row["evidence"]))
        self.task["metadata"]["category"] = "收纳盒"
        row, _ = self.result()
        self.assertEqual(("not_applicable", "pass", "rule_not_applicable"),
                         (row["applicability"], row["label"], row["reason_code"]))

    def test_absent_unreadable_and_confirmed_violation_priority(self):
        self.label["model"] = fact(status="unreadable")
        self.assertEqual("ambiguous", self.result()[0]["label"])
        self.label["model"] = fact(status="absent")
        self.cert["end_date"] = fact(page=2, status="unreadable")
        row, _ = self.result()
        self.assertEqual("reject", row["label"])
        self.assertIn("第 1 项", row["reason"])

    def test_number_requires_uppercase_six_ascii_digits_after_nfkc(self):
        for value, expected in (("  ＱＬＡＢ－００００１２　", "pass"), ("qlab-000012", "reject"),
                                ("QLAB-00012", "reject"), ("QLAB-OO0012", "reject"),
                                ("QLAB-١٢٣٤٥٦", "reject"), ("QLAB-1000012", "reject")):
            with self.subTest(value=value):
                self.label["material_number"] = fact(value)
                self.assertEqual(expected, self.result()[0]["label"])

    def test_model_o_zero_wildcard_and_closed_date(self):
        self.assertEqual("pass", self.result()[0]["label"])
        self.label["model"] = fact("ab 12O")
        self.task["metadata"]["declared_model"] = "AB-120"
        self.assertEqual("reject", self.result()[0]["label"])
        self.label["model"] = fact("AB-120")
        self.cert["covered_models"] = fact(["AB-12*", "AB"], 2)
        self.assertEqual("reject", self.result()[0]["label"])
        self.cert["covered_models"] = fact(["AB-120"], 2)
        self.task["review_date"] = self.cert["start_date"]["raw_value"]
        self.assertEqual("pass", self.result()[0]["label"])
        self.cert["end_date"] = fact("2028-02-30", 2)
        self.assertEqual("reject", self.result()[0]["label"])
        self.cert["end_date"] = fact("2028-01-31", 2)
        self.assertEqual("reject", self.result()[0]["label"])
        self.cert["end_date"] = fact(status="absent", page=2)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_label_conflict_precedes_known_failure_and_void_excludes(self):
        duplicate = deepcopy(self.label)
        duplicate["material_number"] = fact("QLAB-000013")
        self.facts["labels"].append(duplicate)
        self.cert["end_date"] = fact("2027-02-01", 2)
        row, checks = self.result()
        self.assertEqual(("ambiguous", "b001_material_conflict"), (row["label"], row["reason_code"]))
        self.assertEqual("5", checks[-1]["clause_id"])
        duplicate["voided"] = fact(True)
        self.assertEqual("reject", self.result()[0]["label"])
        self.label["voided"] = fact(True)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_document_conflict_precedes_failure_and_only_same_number_conflicts(self):
        duplicate = deepcopy(self.cert)
        duplicate["end_date"] = fact("2028-04-01", 2)
        self.facts["certificates"].append(duplicate)
        self.label["model"] = fact(status="absent")
        self.assertEqual("b001_material_conflict", self.result()[0]["reason_code"])
        duplicate["material_number"] = fact("QLAB-000013", 2)
        self.assertEqual("reject", self.result()[0]["label"])
        duplicate["material_number"] = fact("QLAB-000012", 2)
        duplicate["voided"] = fact(True, 2)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_cross_source_mismatch_and_distinct_label_fields(self):
        self.cert["material_number"] = fact("QLAB-000013", 2)
        self.cert["end_date"] = fact(status="unreadable", page=2)
        row, _ = self.result()
        self.assertEqual("reject", row["label"])
        self.assertIn("编号与证明不一致", row["reason"])
        self.cert["material_number"] = fact("QLAB-000012", 2)
        self.cert["end_date"] = fact("2028-02-29", 2)
        second = deepcopy(self.label)
        self.label["material_number"] = fact(status="absent")
        second["model"] = fact(status="absent")
        self.facts["labels"].append(second)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_no_material_and_design_only_are_rejected(self):
        self.task["metadata"]["material_context"] = {"package": {"source_type": "design"}}
        self.assertEqual("reject", self.result()[0]["label"])
        self.task["materials"] = []
        row, _ = self.result()
        self.assertEqual(("reject", []), (row["label"], row["evidence"]))

    def test_coverage_scan_is_not_field_readability(self):
        self.facts["label_scan"] = fact(status="occluded")
        self.assertEqual("ambiguous", self.result()[0]["label"])
        self.cert["end_date"] = fact("2028-02-30", 2)
        self.assertEqual("reject", self.result()[0]["label"])

    def test_same_document_can_span_pages_and_retain_both_references(self):
        last_page = self.task["materials"][1] | {"material_id": "certificate-last", "page_index": 8}
        self.task["materials"].append(last_page)
        self.cert["end_date"] = fact("2028-02-29", 3)
        row, _ = self.result()
        self.assertEqual("pass", row["label"])
        self.assertTrue({("certificate", 4), ("certificate-last", 8)} <= {
            (ref["material_id"], ref["page_index"]) for ref in row["evidence"]})

    def test_fact_sources_map_to_real_pages_and_check_bboxes(self):
        results, checks = self.result()
        self.assertTrue(any(ref["material_id"] == "certificate" and ref["page_index"] == 4
                            and ref.get("bbox") == [0.1, 0.5, 0.4, 0.8] for ref in results["evidence"]))
        self.assertTrue(any(c["clause_id"] == "4" and c["rule_quote"] and c["evidence"] for c in checks))
        for page, bbox in ((0, [0.1, 0.5, 0.4, 0.8]), (True, [0.1, 0.5, 0.4, 0.8]),
                           (2, [0.5, 0.5, 0.4, 0.8]), (2, None)):
            self.cert["end_date"] = fact("2028-02-29", page, bbox=bbox)
            with self.subTest(page=page, bbox=bbox), self.assertRaises(ValueError):
                self.result()

    def test_pipeline_one_fact_call_and_offline_applicability(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            version = write_artifact(root / "artifact", self.policy, DIGEST)
            frozen = read_artifact(root / "artifact", CONTRACTS, DIGEST)
            for material in self.task["materials"]:
                (root / material["relative_path"]).write_bytes(b"stub image")
            client = Mock()
            client.chat.return_value = json.dumps(self.facts)
            traces = []
            pipeline = AuditPipeline(frozen, Mock(), client, CONTRACTS, [], traces)
            row = pipeline.audit(self.task, root)
            self.assertEqual(("pass", version), (row["label"], row["artifact_version"]))
            client.chat.assert_called_once()
            self.assertEqual("b001_evidence", client.chat.call_args.kwargs["stage"])
            self.assertNotIn("Ａｂ－１２", client.chat.call_args.args[0][0]["text"])
            self.assertEqual("b001_rule_engine", traces[-1]["stage"])
            self.assertEqual("certificate", traces[-1]["facts"]["certificates"][0]["end_date"]["sources"][0]["material_id"])
            client.reset_mock()
            self.task["metadata"]["category"] = "不属于桌面灯"
            row = pipeline.audit(self.task, root / "absent")
            self.assertEqual("not_applicable", row["applicability"])
            client.chat.assert_not_called()
            self.task["metadata"]["category"] = "桌面灯"
            row = pipeline.audit(self.task, root / "absent")
            self.assertEqual(("error", None), (row["execution_status"], row["label"]))
            client.chat.assert_not_called()

    def test_pipeline_retries_bad_structure_and_errors_if_retry_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for material in self.task["materials"]:
                (root / material["relative_path"]).write_bytes(b"stub image")
            client = Mock()
            client.chat.side_effect = ["{}", json.dumps(self.facts), "{}", "{}"]
            traces = []
            pipeline = AuditPipeline(self.policy | {"artifact_version": "offline"}, Mock(), client, CONTRACTS, [], traces)
            self.assertEqual("pass", pipeline.audit(self.task, root)["label"])
            self.assertEqual(("b001_rule_engine", 2), (traces[-1]["stage"], client.chat.call_count))
            row = pipeline.audit(self.task, root)
            self.assertEqual(("error", None), (row["execution_status"], row["label"]))
            self.assertEqual(4, client.chat.call_count)
            self.assertEqual([], CONTRACTS.prediction_errors(row, self.task, "offline"))

    def test_versioned_build_and_legacy_direct_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("first", "second"):
                write_artifact(root / name, self.policy, DIGEST)
            self.assertEqual(DIGEST(root / "first"), DIGEST(root / "second"))
            manifest = json.loads((root / "first" / "artifact_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(62, len(manifest["entries"]))
            b001 = {item["path"]: item["sha256"] for item in manifest["entries"] if item["rule_id"] == "B001"}
            self.assertEqual({"b001/3.0", "b001/3.1"}, set(b001))
            self.assertEqual(2, len(set(b001.values())))
            sop_file = root / "first" / "b001/3.0/sop.json"
            sop_file.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "B001@3.0"):
                read_artifact(root / "first", CONTRACTS, DIGEST)
            rules = [row for row in RULES if row["rule_id"] == "B001"]
            client = Mock()
            compile_plans(build_policy(rules, CONFIG), client)
            client.analyze_rule.assert_not_called()
            legacy = build_policy(rules, CONFIG | {"b001_mode": "direct"})
            write_artifact(root / "legacy", legacy, DIGEST)
            self.assertNotIn("structured_rules", read_artifact(root / "legacy", CONTRACTS, DIGEST))
            with self.assertRaisesRegex(ValueError, "原文"):
                build_policy([rules[0] | {"rule_text": "其他文本"}], CONFIG)

    def test_cli_infer_uses_artifact_for_both_versions_and_writes_trace(self):
        self.label.update(carrier=fact("tag"), connected=fact(True))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifacts, output = root / "bundle", root / "predictions.jsonl"
            self.assertEqual(0, main(["build", "--rules", str(DEMO / "rules.jsonl"),
                                      "--config", str(DEMO / "config.json"), "--out", str(artifacts)]))
            variant = self.task | {"audit_unit_id": "second-version", "rule_version": "3.1"}
            tasks = [self.task, variant]
            task_file = root / "tasks.jsonl"
            task_file.write_text("".join(json.dumps(row) + "\n" for row in tasks), encoding="utf-8")
            for material in self.task["materials"]:
                (root / material["relative_path"]).write_bytes(b"stub image")
            client = Mock()
            client.chat.return_value = json.dumps(self.facts)
            with patch("audit_agent.cli.make_client", return_value=client):
                self.assertEqual(0, main(["infer", "--input", str(task_file), "--artifacts", str(artifacts),
                                          "--out", str(output)]))
            predictions = CONTRACTS.read_rows(output, False)
            self.assertEqual(["pass", "reject"], [row["label"] for row in predictions])
            for row, task in zip(predictions, tasks):
                self.assertEqual([], CONTRACTS.prediction_errors(row, task))
            trace = CONTRACTS.read_rows(Path(str(output) + ".trace.jsonl"), False)
            self.assertEqual(["3.0", "3.1"], [row["rule_version"] for row in trace if row["stage"] == "b001_rule_engine"])
            self.assertEqual(2, client.chat.call_count)


if __name__ == "__main__":
    unittest.main()
