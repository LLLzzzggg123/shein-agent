import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, PropertyMock, patch

from audit_agent.tools import ToolRegistry
from audit_product.services.rules import RuleService
from audit_product.services.runs import AUDIT_UNIT, RULE_ID, RULE_VERSION, RunService
from audit_product.storage import ProductStore, UnitSpec, open_database
from audit_product.tests.support import enter


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        temporary = enter(self, TemporaryDirectory())
        self.db = Path(temporary) / "product.sqlite"
        self.rules = RuleService(self.db)
        self.runs = RunService(self.db)
        self.runs.initialize()
        self.official = self.rules.import_official()

    def wait_for_task(self, batch_id, terminal_only=True):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            task = next(row for row in self.runs.list_runs() if row["batch_id"] == batch_id)
            if not terminal_only or task["status"] in ("succeeded", "failed"):
                return task
            sleep(0.01)
        self.fail(f"任务未完成: {batch_id}")

    def test_official_rules_and_bad_row_diagnostics_are_idempotent(self):
        self.assertEqual(self.official["added"], 60)
        self.assertEqual(self.rules.import_official()["import_id"], self.official["import_id"])
        rules = self.rules.list_rules()
        self.assertEqual(len(rules), 60)
        self.assertEqual(rules[0]["rule_id"], "R001")
        self.assertTrue(rules[0]["rule_text"])
        self.assertEqual(rules[-1]["rule_id"], "R060")

        rows = [
            b'{"rule_id":"R001","version":"3.1","rule_text":"new"}',
            b'{"rule_id":"R001","version":"3.0","rule_text":"conflict"}',
            b'',
            b'{"rule_id":"R002","rule_id":"R003","version":"3.0","rule_text":"duplicate key"}',
            b'{"rule_id":"R002","version":"3.1"}',
            b'{"rule_id":"R001","version":"3.1","rule_text":"new"}',
            b'\xff',
        ]
        data = b"\n".join(rows)
        with ThreadPoolExecutor(2) as executor:
            outcomes = list(executor.map(lambda _: self.rules.import_bytes("mixed.jsonl", data), range(2)))
        applied = next(outcome for outcome in outcomes if not outcome["reused"])
        self.assertEqual((applied["added"], applied["duplicates"], applied["bad_count"]), (1, 1, 4))
        self.assertEqual({outcome["import_id"] for outcome in outcomes}, {applied["import_id"]})
        reopened = RuleService(self.db)
        self.assertEqual(len(reopened.list_imports()), 2)
        self.assertEqual(len(reopened.list_rules()), 61)
        self.assertEqual(
            [(row["source_line"], row["error_code"]) for row in reopened.list_bad_rules(applied["import_id"])],
            [(2, "rule_conflict"), (4, "invalid_json"), (5, "invalid_fields"), (7, "invalid_utf8")],
        )

    def test_offline_build_and_historical_result_survive_reopening(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}), patch("audit_product.services.runs.make_tools") as tools:
            batch_id = self.runs.submit()
            task = self.wait_for_task(batch_id)
            tools.assert_not_called()

        self.assertEqual((task["status"], task["workbench_mode"]), ("succeeded", "demo"))
        attempt_id = task["attempt_id"]
        result = self.runs.result(attempt_id)
        self.assertEqual(result["build"]["rules"], 1)
        self.assertEqual(result["audit"]["audit_unit_id"], AUDIT_UNIT)
        self.assertEqual(result["audit"]["label"], "pass")
        self.assertIn("demo_source", result)
        self.assertNotEqual(result["build"]["artifact_version"], result["audit"]["artifact_version"])

        with open_database(self.db) as connection:
            store = ProductStore(connection)
            row = store.get_attempt(attempt_id)
            self.assertEqual(json.loads(row["result_json"]), result)
            self.assertEqual(json.loads((self.db.parent / row["result_ref"]).read_text()), result)
            asset = self.db.parent / "artifacts" / batch_id / "artifact_manifest.json"
            self.assertEqual(len(json.loads(asset.read_text())["entries"]), 1)

        reopened = RunService(self.db)
        reopened.initialize()
        self.assertEqual(reopened.list_runs(), [task])
        self.assertEqual(reopened.result(attempt_id), result)

    def test_single_job_lock_and_single_remote_call_on_agent_retry(self):
        started, release = Event(), Event()
        queued, dispatch = Event(), Event()

        def hold_before_claim(*args):
            queued.set()
            if dispatch.wait(timeout=5):
                original_run(*args)

        def malformed_reply(*args, **kwargs):
            started.set()
            release.wait(timeout=5)
            return "{}"

        original_run = self.runs._run
        with (
            patch.object(RunService, "mode", new_callable=PropertyMock, return_value="live"),
            patch.object(self.runs, "_run", side_effect=hold_before_claim),
            patch("audit_product.services.runs.make_tools") as tools,
        ):
            chat = Mock(side_effect=malformed_reply)
            tools.return_value = ToolRegistry({"chat": chat})
            batch_id = self.runs.submit()
            try:
                self.assertTrue(queued.wait(timeout=5))
                self.assertEqual(self.wait_for_task(batch_id, terminal_only=False)["status"], "queued")
                dispatch.set()
                self.assertTrue(started.wait(timeout=5))
                self.assertEqual(self.wait_for_task(batch_id, terminal_only=False)["status"], "running")
                other = RunService(self.db)
                other.initialize()
                with self.assertRaisesRegex(ValueError, "已有任务"):
                    other.submit()
            finally:
                dispatch.set()
                release.set()
            task = self.wait_for_task(batch_id)
            chat.assert_called_once()

        self.assertEqual((task["status"], task["error_code"]), ("failed", "single_request_limit"))
        result = self.runs.result(task["attempt_id"])
        self.assertEqual(result["audit"]["artifact_version"], result["build"]["artifact_version"])
        self.assertEqual(result["audit"]["execution_status"], "error")
        self.assertNotIn("demo_source", result)

    def test_live_audit_uses_fresh_build_and_reports_agent_usage(self):
        def tool_factory(policy, events, *, require_key):
            self.assertEqual(policy["model"], "fixture-audit-model")

            def reply(_content, *, model, uid, stage, json_format):
                self.assertEqual(model, "fixture-audit-model")
                events.append({
                    "kind": "api_call", "audit_unit_id": uid, "stage": stage, "model": model,
                    "endpoint": "mock", "usage": {"total_tokens": 12}, "latency_ms": 1,
                })
                page = [{"page": 1}]
                return json.dumps({
                    "main_occluded": {"status": "observed", "raw_value": False, "sources": page},
                    "main_anchors": {"status": "observed", "raw_value": [], "sources": page},
                    "supplement_views": {"status": "observed", "raw_value": [], "sources": page},
                })
            return ToolRegistry({"chat": reply})

        with (
            patch.dict(os.environ, {"O2_AUDIT_MODEL": "fixture-audit-model"}),
            patch.object(RunService, "mode", new_callable=PropertyMock, return_value="live"),
            patch("audit_product.services.runs.make_tools", side_effect=tool_factory),
        ):
            task = self.wait_for_task(self.runs.submit())

        self.assertEqual((task["status"], task["workbench_mode"]), ("succeeded", "live"))
        result = self.runs.result(task["attempt_id"])
        self.assertEqual(result["audit"]["artifact_version"], result["build"]["artifact_version"])
        self.assertEqual(result["audit"]["label"], "pass")
        self.assertTrue(result["audit"]["evidence"])
        self.assertEqual(result["usage"], {"calls": 1, "tokens": 12, "latency_ms": 1})

    def test_interrupted_tasks_keep_ids_without_replaying_requests(self):
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            unit = UnitSpec(AUDIT_UNIT, RULE_ID, RULE_VERSION)
            for batch_id in ("queued", "running", "legacy"):
                mode = None if batch_id == "legacy" else "live"
                store.create_batch(batch_id, "build", "inputs.jsonl", "a" * 64, [unit], workbench_mode=mode)
            attempt_id = store.pending_attempts("running")[0]["attempt_id"]
            token = store.claim_attempt(attempt_id, "stopped")

        with patch("audit_product.services.runs.make_tools") as tools:
            before = self.runs.list_runs()
            self.runs.initialize()
            tools.assert_not_called()
        after = self.runs.list_runs()
        self.assertEqual([row["attempt_id"] for row in before], [row["attempt_id"] for row in after])
        self.assertEqual({row["error_code"] for row in after}, {"workbench_interrupted"})
        self.assertTrue(all(row["status"] == "failed" for row in after))
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            self.assertFalse(store.finish_attempt(attempt_id, token, result_ref="stale.json"))
            self.assertEqual(len(store.pending_attempts("legacy")), 1)
