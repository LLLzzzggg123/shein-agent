"""验证工具扩展、OCR 回退和用量统计的集成。

通过模拟工具测试注册、替换、规则解读以及从 OCR 退到原图的顺序。
通过模拟 HTTP 传输复现成功、限流与缺密钥，并用 CLI 验证预测和用量报告。
测试还覆盖 P95、缓存比例和已有报告文件的保护。
"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from audit_agent.io.rule_artifacts import build_policy, compile_plans
from audit_agent.cli import main
from audit_agent.tools.qwen_client import QwenClient
from audit_agent.workflows.audit_pipeline import AuditPipeline
from audit_agent.tools import ToolRegistry
from audit_agent.io.usage_report import UsageMeter

from test_packaging_certificate import CONFIG, CONTRACTS, DEMO, RULES


class ToolTests(unittest.TestCase):
    def test_replacing_one_tool_keeps_the_original_registry(self):
        original, replacement = Mock(return_value="原工具"), Mock(return_value="新工具")
        tools = ToolRegistry().with_tool("ocr", original)
        self.assertEqual("新工具", tools.with_tool("ocr", replacement).call("ocr", "图", "unit"))
        self.assertEqual("原工具", tools.call("ocr", "图", "unit"))
        with self.assertRaisesRegex(ValueError, "未注册工具"):
            tools.call("chat")

    def test_injected_ocr_falls_back_to_image_after_need_image(self):
        rules = [rule for rule in RULES if rule["rule_id"] == "R001"]
        policy = build_policy(rules, CONFIG | {"advanced_structured_rules": []}) | {"artifact_version": "offline"}
        plan = {"route": "ocr", "keywords": ["型号"], "fallback": "需要看原图",
                "evidence": [{"fact": "包装型号", "source": "包装正面", "kind": "text"}]}
        lookup = Mock(return_value=plan)
        compile_plans(policy, tools=ToolRegistry().with_tool("analyze_rule", lookup))
        lookup.assert_called_once()

        ocr = Mock(return_value=[{"text": "A-123"}])
        image_result = {"label": "pass", "applicability": "applicable", "reason": "包装型号符合",
                        "evidence": [{"page": 1, "fact": "型号 A-123"}]}
        chat = Mock(side_effect=[json.dumps({"need_image": True}), json.dumps(image_result, ensure_ascii=False)])
        tools = ToolRegistry().with_tool("ocr", ocr).with_tool("chat", chat)
        task = {"audit_unit_id": "unit", "sample_id": "sample", "rule_id": "R001", "rule_version": "3.0",
                "review_date": "2032-01-01", "metadata": {"declared_model": "A-123"},
                "materials": [{"material_id": "package", "page_index": 4, "relative_path": "pack.png",
                               "role": "package_photos", "media_type": "image/png"}]}
        events, traces = [], []
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / "pack.png").write_bytes(b"test")
            outcome = AuditPipeline(policy, Mock(), None, CONTRACTS, events, traces, tools=tools).audit(task, source)
        self.assertEqual("pass", outcome["label"])
        self.assertEqual("package", outcome["evidence"][0]["material_id"])
        self.assertEqual(4, outcome["evidence"][0]["page_index"])
        ocr.assert_called_once()
        self.assertEqual(["ocr_audit", "image_audit"], [item.kwargs["stage"] for item in chat.call_args_list])
        self.assertEqual("model_needs_image", events[-1]["fallback"])
        self.assertEqual(["ocr_audit", "image_audit"], [row["stage"] for row in traces])
        self.assertFalse(CONTRACTS.prediction_errors(outcome, task, "offline"))


class UsageTests(unittest.TestCase):
    def test_cli_reports_real_request_metrics_with_a_stub_transport(self):
        task = {"audit_unit_id": "unit", "sample_id": "sample", "rule_id": "R014", "rule_version": "3.0",
                "review_date": "2032-02-29", "metadata": {},
                "materials": [{"material_id": "package", "page_index": 1, "relative_path": "pack.png",
                               "role": "package_photos", "media_type": "image/png"}]}
        reply = {"batch_number": {"status": "observed", "raw_value": "20320229-001", "sources": [{"page": 1}]}}
        body = {"choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pack.png").write_bytes(b"test")
            tasks, output = root / "tasks.jsonl", root / "predictions.jsonl"
            tasks.write_text(json.dumps(task) + "\n", encoding="utf-8")
            artifact = root / "artifact"
            self.assertEqual(0, main(["build", "--rules", str(DEMO / "rules.jsonl"),
                                      "--config", str(DEMO / "config.json"), "--out", str(artifact)]))
            with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-test-key"}), patch(
                "audit_agent.tools.qwen_client.urlopen", return_value=io.BytesIO(json.dumps(body).encode())
            ):
                self.assertEqual(0, main(["infer", "--input", str(tasks), "--artifacts", str(artifact), "--out", str(output)]))
            report = json.loads(Path(f"{output}.usage.json").read_text(encoding="utf-8"))
            calls = CONTRACTS.read_rows(Path(f"{output}.usage.jsonl"), False)
            self.assertEqual(1, report["calls"])
            self.assertEqual(15, report["tokens"]["total"])
            self.assertEqual("advanced_evidence", calls[0]["stage"])
            self.assertEqual("pass", CONTRACTS.read_rows(output, False)[0]["label"])

    def test_http_calls_report_usage_time_and_errors(self):
        events = []
        client = QwenClient("offline-test-key", events)
        url = "https://example.com/chat?private=fixture"
        payload = {"model": "mock"}
        response = io.BytesIO(b'{"usage":{"prompt_tokens":12,"completion_tokens":3}}')
        error = HTTPError(url, 429, "rate limited", None, None)
        with patch("audit_agent.tools.qwen_client.urlopen", side_effect=[response, error]):
            client.post(url, payload, uid="unit", stage="image_audit", timeout=10)
            with self.assertRaisesRegex(RuntimeError, "http_429"):
                client.post(url, payload, uid="unit", stage="image_audit", timeout=10)
        with self.assertRaisesRegex(RuntimeError, "missing_api_key"):
            QwenClient("", events).post(url, payload, uid="unit", stage="ocr", timeout=10)

        outcomes = UsageMeter()
        outcomes.record_events([{"stage": "rule_memory"}, *events])
        report = outcomes.summary()
        self.assertEqual(2, report["calls"])
        self.assertEqual(1, report["errors"])
        self.assertEqual(1, report["calls_without_usage"])
        self.assertEqual(15, report["tokens"]["total"])
        self.assertGreaterEqual(report["latency_ms"]["max"], 0)
        self.assertEqual("https://example.com/chat", report["error_calls"][0]["endpoint"])

    def test_reports_use_nearest_rank_and_keep_existing_file_pair(self):
        meter = UsageMeter()
        for latency in range(1, 21):
            meter.record(audit_unit_id="case", stage="ocr", model="mock", endpoint="https://example.com",
                         usage={"input_tokens": 15, "output_tokens": 5, "cached_tokens": 3}, latency_ms=latency)
        self.assertEqual(19, meter.summary()["latency_ms"]["p95"])
        self.assertEqual(0.2, meter.summary()["api_cache"]["hit_rate"])
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            summary_path, rows_path = output / "usage.json", output / "usage.jsonl"
            meter.write(summary_path, rows_path)
            original = (summary_path.read_bytes(), rows_path.read_bytes())
            with self.assertRaises(FileExistsError):
                UsageMeter().write(summary_path, rows_path)
            self.assertEqual(original, (summary_path.read_bytes(), rows_path.read_bytes()))


if __name__ == "__main__":
    unittest.main()
