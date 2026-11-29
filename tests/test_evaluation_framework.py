"""评估接口、插件扩展和进程隔离的离线回归。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audit_agent.cli import main
from audit_agent.evaluation.runner import run_plugin
from audit_agent.plugins.base import PluginSpec
from audit_agent.plugins.registry import load_plugins

from test_packaging_certificate import fixture


def records():
    task, _ = fixture()
    box = [0.1, 0.1, 0.5, 0.25]
    citation = {"material_id": task["materials"][0]["material_id"], "page_index": 1,
                "fact": "型号：AB-12", "bbox": box}
    prediction = {key: task[key] for key in ("audit_unit_id", "rule_id", "rule_version")}
    prediction.update(label="pass", applicability="applicable", execution_status="completed", reason_code="valid",
                      reason="符合要求", artifact_version="audit-test", trace_id="t1", latency_ms=0.0,
                      cost_units=None, evidence=[citation])
    reference = {key: prediction[key] for key in ("audit_unit_id", "rule_id", "rule_version", "label", "applicability")}
    reference["evidence"] = [{"material_id": citation["material_id"], "page_index": 1,
                              "visible_facts": [{"text": "型号：AB-12", "readable": True, "bbox": box}]}]
    return task, prediction, reference


class EvaluationTests(unittest.TestCase):
    def test_cli_quality_and_evidence_use_the_same_fixture(self):
        data = records()
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            paths = [folder / f"{label}.jsonl" for label in ("inputs", "outputs", "references")]
            for path, case in zip(paths, data):
                path.write_text(json.dumps(case, ensure_ascii=False) + "\n", encoding="utf-8")
            for plugin in ("quality", "evidence"):
                with self.subTest(plugin=plugin):
                    report_path = folder / f"{plugin}.json"
                    self.assertEqual(0, main(["evaluate", "--plugin", plugin, "--inputs", str(paths[0]),
                                              "--outputs", str(paths[1]), "--references", str(paths[2]),
                                              "--out", str(report_path)]))
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                    self.assertEqual([], report["errors"])
                    self.assertEqual(plugin, report["plugin_id"])
                    if plugin == "quality":
                        self.assertEqual(1, report["metrics"]["quality"])
                    else:
                        self.assertEqual(1, report["metrics"]["exact_text_matches"])
                        self.assertEqual(1, report["metrics"]["matching_regions"])

    def test_registry_configuration_does_not_disable_existing_registry(self):
        registry = load_plugins({"plugins": {"quality": {"enabled": False},
                                             "my_plugin": {"entry": "my_module:evaluate", "version": "2.0"}}})
        self.assertTrue(load_plugins()["quality"].enabled)
        self.assertEqual("2.0", registry["my_plugin"].version)
        self.assertEqual("plugin_disabled", run_plugin(registry["quality"], [], [], [], protocol_dir=".")["errors"][0]["code"])

    def test_plugin_failures_are_isolated_and_do_not_get_inference_key(self):
        definitions = """
import os
import time

def update(inputs, outputs, references, context):
    inputs[0]["audit_unit_id"] = "modified"
    return {"metrics": {}}

def crash(*args):
    raise RuntimeError("fixture failure")

def slow(*args):
    time.sleep(5)

def bad(*args):
    return {"metrics": {"broken": float("nan")}}

def healthy(inputs, outputs, references, context):
    return {"plugin_id": context["plugin_id"], "plugin_version": context["plugin_version"],
            "input_schema_version": context["schema_version"],
            "metrics": {"credential_present": "OPENAI_API_KEY" in os.environ}, "diagnostics": [], "errors": []}
"""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "plugin_fixture.py").write_text(definitions, encoding="utf-8")
            data = [{"audit_unit_id": "original"}]
            for entry, code, timeout in (("update", "plugin_input_mutation", 10), ("crash", "plugin_failed", 10),
                                         ("slow", "plugin_timeout", 0.2), ("bad", "plugin_invalid_output", 10)):
                with self.subTest(entry=entry):
                    spec = PluginSpec(entry, f"plugin_fixture:{entry}")
                    report = run_plugin(spec, data, [], [], protocol_dir=folder, timeout=timeout)
                    self.assertEqual(code, report["errors"][0]["code"])
                    self.assertEqual([{"audit_unit_id": "original"}], data)
            with patch.dict(os.environ, {"OPENAI_API_KEY": "offline-fixture"}):
                spec = PluginSpec("healthy", "plugin_fixture:healthy")
                result = run_plugin(spec, data, [], [], protocol_dir=folder)
            self.assertEqual([], result["errors"])
            self.assertFalse(result["metrics"]["credential_present"])


if __name__ == "__main__":
    unittest.main()
