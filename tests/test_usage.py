"""usage 归一化、聚合和报告写入的离线测试。"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from audit_agent.cli import load_env_file, protocol_directory
from audit_agent.io.usage_report import UsageMeter, normalize_usage
from audit_agent.tools.qwen_client import QwenClient


class NormalizeUsageTests(unittest.TestCase):
    def test_chat_usage(self):
        usage = {
            "prompt_tokens": 4512,
            "completion_tokens": 169,
            "total_tokens": 4681,
            "prompt_tokens_details": {"cached_tokens": 0, "image_tokens": 1532},
        }
        result = normalize_usage(usage)
        self.assertEqual(result["prompt_tokens"], 4512)
        self.assertEqual(result["completion_tokens"], 169)
        self.assertEqual(result["total_tokens"], 4681)
        self.assertEqual(result["cached_tokens"], 0)
        self.assertEqual(result["image_tokens"], 1532)
        self.assertEqual(result["cache_hit_rate"], 0.0)

    def test_ocr_usage(self):
        usage = {
            "input_tokens": 1580,
            "output_tokens": 258,
            "total_tokens": 1838,
            "input_tokens_details": {"text_tokens": 48, "image_tokens": 1532},
        }
        result = normalize_usage(usage)
        self.assertEqual(result["prompt_tokens"], 1580)
        self.assertEqual(result["completion_tokens"], 258)
        self.assertEqual(result["total_tokens"], 1838)
        self.assertIsNone(result["cached_tokens"])
        self.assertEqual(result["image_tokens"], 1532)
        self.assertIsNone(result["cache_hit_rate"])

    def test_missing_usage(self):
        result = normalize_usage(None)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens",
                    "cached_tokens", "image_tokens", "cache_hit_rate"):
            self.assertIsNone(result[key])

    def test_total_is_derived_when_missing(self):
        result = normalize_usage({"prompt_tokens": 10, "completion_tokens": 5})
        self.assertEqual(result["total_tokens"], 15)

    def test_cache_hit_rate(self):
        result = normalize_usage({
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": 40},
        })
        self.assertEqual(result["cached_tokens"], 40)
        self.assertAlmostEqual(result["cache_hit_rate"], 0.4)

    def test_zero_prompt_has_no_cache_rate(self):
        result = normalize_usage({"prompt_tokens": 0, "prompt_tokens_details": {"cached_tokens": 0}})
        self.assertIsNone(result["cache_hit_rate"])


class UsageMeterTests(unittest.TestCase):
    def make_meter(self):
        meter = UsageMeter()
        meter.record(audit_unit_id="u1", stage="image_audit", model="qwen3.7-flash",
                     endpoint="chat",
                     usage={"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
                            "prompt_tokens_details": {"cached_tokens": 40, "image_tokens": 20}},
                     latency_ms=100)
        meter.record(audit_unit_id="u1", stage="rule_analysis", model="qwen3.7-flash",
                     endpoint="chat",
                     usage={"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55,
                            "prompt_tokens_details": {"cached_tokens": 10}},
                     latency_ms=50)
        meter.record(audit_unit_id="u2", stage="ocr", model="qwen3.5-ocr", endpoint="ocr",
                     usage={"input_tokens": 200, "output_tokens": 20, "total_tokens": 220,
                            "input_tokens_details": {"image_tokens": 150}},
                     latency_ms=80)
        return meter

    def test_summary_tokens(self):
        summary = self.make_meter().summary()
        self.assertEqual(summary["calls"], 3)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(summary["tokens"], {
            "prompt": 350, "completion": 35, "total": 385, "cached": 50, "image": 170})
        self.assertEqual(summary["calls_without_usage"], 0)

    def test_summary_cache(self):
        cache = self.make_meter().summary()["api_cache"]
        self.assertEqual(cache["cached_tokens"], 50)
        self.assertEqual(cache["prompt_tokens"], 150)
        self.assertAlmostEqual(cache["hit_rate"], 1 / 3)
        self.assertEqual(cache["calls_with_data"], 2)
        self.assertEqual(cache["calls_total"], 3)
        self.assertAlmostEqual(cache["coverage"], 2 / 3)

    def test_summary_groups_and_latency(self):
        summary = self.make_meter().summary()
        self.assertEqual(summary["by_stage"]["ocr"]["calls"], 1)
        self.assertEqual(summary["by_stage"]["image_audit"]["tokens"]["total"], 110)
        self.assertEqual(summary["by_task"]["u1"]["calls"], 2)
        self.assertEqual(summary["by_task"]["u2"]["tokens"]["total"], 220)
        self.assertEqual(summary["latency_ms"]["max"], 100)
        self.assertEqual(summary["latency_ms"]["total"], 230)

    def test_error_call_is_counted_without_usage(self):
        meter = self.make_meter()
        meter.record(audit_unit_id="u3", stage="image_audit", model="qwen3.7-flash",
                     endpoint="chat", usage=None, latency_ms=30, error="http_500")
        summary = meter.summary()
        self.assertEqual(summary["calls"], 4)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["calls_without_usage"], 1)
        self.assertEqual(summary["error_calls"][0]["error"], "http_500")
        self.assertEqual(summary["api_cache"]["calls_total"], 4)

    def test_write_report(self):
        meter = self.make_meter()
        with tempfile.TemporaryDirectory() as directory:
            json_path = Path(directory) / "usage.json"
            jsonl_path = Path(directory) / "usage.jsonl"
            summary = meter.write(json_path, jsonl_path, extra={"mode": "test"})
            self.assertEqual(summary["mode"], "test")
            written = json.loads(json_path.read_text(encoding="utf-8"))
            rows = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(written["calls"], 3)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["stage"], "image_audit")
            self.assertEqual(rows[0]["cache_hit_rate"], 0.4)


class ClientMeterTests(unittest.TestCase):
    def test_chat_call_is_recorded(self):
        meter = UsageMeter()
        events = []
        client = QwenClient("test-key", events)
        response = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12,
                      "prompt_tokens_details": {"cached_tokens": 5}},
        }
        with patch("audit_agent.tools.qwen_client.urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            reply = client.chat("hi", model="qwen3.7-flash", uid="u1", stage="image_audit")
        meter.record_events(events)
        self.assertEqual(reply, "ok")
        self.assertEqual(len(events), 1)
        self.assertEqual(len(meter.records), 1)
        record = meter.records[0]
        self.assertEqual(record["stage"], "image_audit")
        self.assertTrue(record["endpoint"].endswith("/chat/completions"))
        self.assertEqual(record["total_tokens"], 12)
        self.assertEqual(record["cache_hit_rate"], 0.5)
        self.assertGreaterEqual(record["latency_ms"], 0)

    def test_ocr_call_is_recorded(self):
        meter = UsageMeter()
        events = []
        client = QwenClient("test-key", events)
        response = {
            "output": {
                "choices": [{"message": {"content": [{"ocr_result": {"words_info": [{"text": "型号"}]}}]}}],
                "usage": {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105,
                          "input_tokens_details": {"image_tokens": 80}},
            },
        }
        with patch("audit_agent.tools.qwen_client.urlopen", return_value=io.BytesIO(json.dumps(response).encode())):
            words = client.read_image("data:image/png;base64,xx", "u1")
        meter.record_events(events)
        self.assertEqual(words[0]["text"], "型号")
        record = meter.records[0]
        self.assertTrue(record["endpoint"].endswith("/multimodal-generation/generation"))
        self.assertEqual(record["prompt_tokens"], 100)
        self.assertEqual(record["image_tokens"], 80)
        self.assertIsNone(record["cached_tokens"])
        self.assertIsNone(record["cache_hit_rate"])

    def test_http_error_is_recorded(self):
        meter = UsageMeter()
        events = []
        client = QwenClient("test-key", events)
        error = HTTPError("http://example.invalid", 500, "boom", None, None)
        with patch("audit_agent.tools.qwen_client.urlopen", side_effect=error):
            with self.assertRaises(RuntimeError):
                client.chat("hi", model="qwen3.7-flash", uid="u1", stage="image_audit")
        meter.record_events(events)
        record = meter.records[0]
        self.assertEqual(record["error"], "http_500")
        self.assertIsNone(record["prompt_tokens"])
        self.assertGreaterEqual(record["latency_ms"], 0)


class EnvironmentTests(unittest.TestCase):
    def test_local_env_supplies_pack_and_preserves_exported_values(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"OPENAI_API_KEY": "offline-existing-value"}, clear=True
        ):
            folder = Path(directory)
            env_file = folder / ".env"
            env_file.write_text(f"OPENAI_API_KEY=offline-file-value\nexport O2_PACK='{folder}'\n", encoding="utf-8")
            load_env_file(env_file)
            self.assertEqual("offline-existing-value", os.environ["OPENAI_API_KEY"])
            self.assertEqual(folder / "02_协议与评分" / "校验工具", protocol_directory())


if __name__ == "__main__":
    unittest.main()
