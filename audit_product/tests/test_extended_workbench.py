import csv
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from audit_agent.contracts.official_protocol import write_rows
from audit_agent.evaluation.runner import run_plugin
from audit_agent.tools import ToolRegistry
from streamlit.testing.v1 import AppTest

from audit_product.jobs.executor import BatchExecutor
from audit_product.services.batches import BatchService, PUBLIC_GOLD, batch_metrics
from audit_product.services.evaluations import EvaluationService
from audit_product.services.persistence import PersistenceService
from audit_product.services.review import ReviewService
from audit_product.services.rules import RuleService
from audit_product.services.runs import RunService
from audit_product.services.snapshots import atomic_json
from audit_product.services.versions import VersionService
from audit_product.storage import ProductStore, open_database
from audit_product.views.material import mark_regions
from audit_product.tests.support import enter


class ExtendedWorkbenchTest(unittest.TestCase):
    def setUp(self):
        enter(self, patch.dict(os.environ, {"OPENAI_API_KEY": ""}))
        root = Path(enter(self, TemporaryDirectory()))
        self.runs = RunService(root / "product.sqlite")
        self.runs.initialize()
        self.rules = RuleService(self.runs.db)
        self.rules.import_official()
        self.batches = BatchService(self.runs)
        self.worker = BatchExecutor(self.batches)
        self.review = ReviewService(self.batches)
        self.versions = VersionService(self.batches)

    def test_all_60_build_and_export_same_attempts(self):
        batch_id = self.batches.submit_build(self.batches.rule_options())
        self.worker.drain()
        rows = self.batches.snapshot(batch_id)
        self.assertEqual(len(rows), 60)
        self.assertEqual({row["status"] for row in rows}, {"succeeded"})
        self.assertEqual(len({row["result"]["build"]["artifact_id"] for row in rows}), 60)
        self.assertEqual(len([row for row in rows if row["result"].get("audit")]), 10)
        manifest = self.review.export(batch_id)
        self.assertEqual(manifest["batch_id"], batch_id)
        metrics = batch_metrics(rows, "demo")
        self.assertEqual({key: manifest["metrics"][key] for key in metrics}, metrics)
        self.assertEqual(manifest["metrics"]["model_calls"], 0)
        self.assertEqual(manifest["metrics"]["quality_evaluation"]["all"], 10)
        exported = self.review.download(manifest["export_id"], "units.csv")
        table = list(csv.DictReader(io.StringIO(exported.decode("utf-8-sig"))))
        self.assertEqual([int(unit["attempt_id"]) for unit in table], [row["attempt_id"] for row in rows])
        self.assertEqual([unit["artifact_version"] for unit in table],
                         [row["result"]["build"]["artifact_version"] for row in rows])
        with open_database(self.runs.db) as connection:
            self.assertEqual(ProductStore(connection).summary()["counts"]["exports"], 1)

    def test_one_failed_rule_does_not_hide_other_records_and_retry_is_unique(self):
        batch_id = self.batches.submit_build(
            ["R001@3.0", "R005@3.0"],
            overrides=b'{"rule_id":"R001","version":"3.0","rule_text":null}',
        )
        self.worker.drain()
        failed, passed = self.batches.snapshot(batch_id)
        self.assertEqual(failed["error_code"], "rule_failed")
        self.assertIn("rule_text", failed["result"]["error"])
        self.assertEqual(passed["status"], "succeeded")
        manifest = self.review.export(batch_id)
        self.assertEqual(manifest["units"][0]["prediction_omission"], "rule_failed")
        self.assertEqual(manifest["metrics"]["failed"], 1)
        with ThreadPoolExecutor() as pool:
            ids = list(pool.map(self.batches.retry, [failed["attempt_id"]] * 6))
        self.assertEqual(len(set(ids)), 1)
        self.worker.drain()
        history = self.batches.history(batch_id, failed["unit_key"])
        self.assertEqual([row["attempt_id"] for row in history], [failed["attempt_id"], ids[0]])
        self.assertEqual(history[1]["retry_of"], failed["attempt_id"])

    def test_reopens_the_same_export_and_rejects_changed_files(self):
        batch_id = self.batches.submit_build(["R005@3.0"])
        self.worker.drain()
        original = self.review.export(batch_id)
        export_id = original["export_id"]
        reopened = ReviewService(BatchService(RunService(self.runs.db)))
        record, = reopened.exports(batch_id)
        self.assertEqual(record["export_id"], export_id)
        self.assertEqual(reopened.exported(export_id), original)
        (self.runs.root / record["directory"] / "units.csv").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "哈希不一致"):
            reopened.download(export_id, "units.csv")

    def test_recovery_preserves_finished_and_reuses_running_attempt_id(self):
        batch_id = self.batches.submit_build(["R001@3.0", "R002@3.0", "R003@3.0"])
        finished, interrupted, queued = self.batches.snapshot(batch_id)
        with open_database(self.runs.db) as connection:
            store = ProductStore(connection)
            token = store.claim_attempt(finished["attempt_id"], "old")
            store.finish_attempt(finished["attempt_id"], token, result_ref="runs/old/results.json")
            stale = store.claim_attempt(interrupted["attempt_id"], "old")
        self.worker.drain()
        before, resumed, next_unit = self.batches.snapshot(batch_id)
        self.assertEqual(before, finished | {k: before[k] for k in
                         ("worker_id", "started_at", "finished_at", "status", "result_ref")})
        self.assertEqual(before["result_ref"], "runs/old/results.json")
        self.assertEqual((resumed["attempt_id"], resumed["recovery_count"], resumed["status"]),
                         (interrupted["attempt_id"], 1, "succeeded"))
        self.assertEqual((next_unit["attempt_id"], next_unit["recovery_count"], next_unit["status"]),
                         (queued["attempt_id"], 0, "succeeded"))
        with open_database(self.runs.db) as connection:
            self.assertFalse(ProductStore(connection).finish_attempt(
                interrupted["attempt_id"], stale, result_ref="runs/stale",
            ))

    def test_confirmed_live_budget_is_snapshotted_and_missing_key_pauses(self):
        keys = ["R001@3.0", "R005@3.0"]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only"}):
            with self.assertRaisesRegex(ValueError, "最多 1"):
                self.batches.submit_build(keys)
            with self.assertRaisesRegex(ValueError, "最多 1"):
                self.batches.submit_build(keys, confirmed_calls=2)
            batch_id = self.batches.submit_build(keys, confirmed_calls=1)
        self.worker.drain()
        self.assertEqual(self.batches.batch(batch_id)["execution_mode"], "live")
        self.assertEqual({row["status"] for row in self.batches.snapshot(batch_id)}, {"queued"})

    def test_confirmed_batch_uses_the_bound_build_and_caps_model_requests(self):
        say = Mock(return_value="{}")
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "test-only"}),
            patch("audit_product.services.runs.make_tools", return_value=ToolRegistry({"chat": say})),
        ):
            batch_id = self.batches.submit_build(["R001@3.0", "R005@3.0"], confirmed_calls=1)
            self.worker.drain()
        say.assert_called_once()
        without_sample, audited = self.batches.snapshot(batch_id)
        self.assertEqual(without_sample["status"], "succeeded")
        self.assertEqual(audited["status"], "failed")
        result = audited["result"]
        self.assertEqual(result["audit"]["artifact_version"], result["build"]["artifact_version"])
        self.assertEqual(result["audit_artifact_sha256"], result["build"]["sha256"])
        self.assertEqual(result["audit"]["execution_status"], "error")

    def test_materials_match_exact_page_and_box_draws_pixels(self):
        uid = next(uid for uid, task in self.review.public_tasks().items() if task["rule_id"] == "R005")
        task, root, audit = self.review.reference(uid)
        cite = next(item for item in audit["evidence"] if "bbox" in item)
        invalid = cite | {"page_index": cite["page_index"] + 1}
        pages, valid, unmatched = self.review.materials(task, [cite, invalid])
        key = (cite["material_id"], cite["page_index"])
        self.assertEqual(valid[key], [cite])
        self.assertEqual(unmatched, [(invalid["material_id"], invalid["page_index"])])
        data = self.review.image(root, pages[key])
        image = mark_regions(data, [cite["bbox"]])
        x, y = cite["bbox"][:2]
        self.assertEqual(image.getpixel((round(x * (image.width - 1)), round(y * (image.height - 1)))),
                         (223, 38, 38))

    def test_standard_comparison_reports_public_changes(self):
        record = self.versions.historical_comparison()
        self.assertEqual([len(record[field]) for field in ("new_errors", "fixed", "unchanged")], [3, 2, 7])
        self.assertEqual(record["baseline_accuracy"], 0.75)

    def test_version_binding_rollback_and_durable_checkpoint(self):
        pair = self.versions.prepare_demo()
        first = self.versions.verify(pair["baseline"])[0]
        self.versions.activate(pair["baseline"], expected=None)
        self.versions.activate(pair["candidate"], expected=pair["baseline"])
        with self.assertRaisesRegex(ValueError, "活动版本已切换"):
            self.batches.submit_infer(["R005@3.0"], expected_artifact_id=pair["baseline"])
        candidate_batch = self.batches.submit_infer(["R005@3.0"], expected_artifact_id=pair["candidate"])
        self.worker.drain()
        persistence = PersistenceService(self.runs.db)
        persistence.start()
        checkpoint = persistence.save_checkpoint()
        self.assertIsNotNone(checkpoint["entities"]["结果"])
        self.assertEqual(checkpoint["entities"]["版本"], pair["candidate"])
        restored = self.versions.rollback(pair["baseline"], expected=pair["candidate"])
        self.assertEqual(restored["sha256"], first["sha256"])
        baseline_batch = self.batches.submit_infer(["R005@3.0"], expected_artifact_id=pair["baseline"])
        self.assertEqual(self.batches.batch(candidate_batch)["artifact_id"], pair["candidate"])
        self.assertEqual(self.batches.batch(baseline_batch)["artifact_id"], pair["baseline"])
        restarted = PersistenceService(self.runs.db)
        self.assertEqual(restarted.start()["startup_count"], 2)
        self.assertEqual({row["状态"] for row in restarted.status()[1]}, {"一致"})

    def test_formal_gate_checks_candidate_artifact_version(self):
        pair = self.versions.prepare_demo()
        root = self.batches.root
        baseline = self.versions.register(root / self.versions.artifact(pair["baseline"])["directory"])
        candidate = self.versions.register(root / self.versions.artifact(pair["candidate"])["directory"],
                                           parent_id=baseline["artifact_id"])
        self.versions.activate(baseline["artifact_id"], expected=None)
        with self.assertRaisesRegex(ValueError, "官方门槛"):
            self.versions.activate(candidate["artifact_id"], expected=baseline["artifact_id"])
        payload = root / "evaluation-inputs"
        payload.mkdir()
        tasks = [(uid, task) for uid, task in self.review.public_tasks().items() if task["rule_id"] == "R005"]
        refs = {row["audit_unit_id"]: row for row in self.batches.contracts.read_rows(PUBLIC_GOLD, False)}
        for name, (uid, task) in zip(("repair", "protected"), tasks):
            audit = self.review.reference(uid)[2]
            for label, row in (("inputs", task), ("references", refs[uid]),
                               ("baseline", audit | {"artifact_version": baseline["artifact_version"]}),
                               ("candidate", audit)):
                write_rows(payload / f"{name}.{label}.jsonl", [row])
        evidence = self.versions.assess(baseline["artifact_id"], candidate["artifact_id"], payload)
        self.assertFalse(evidence["comparison"]["promotion_eligible"])
        for name, (uid, _) in zip(("repair", "protected"), tasks):
            path = payload / f"{name}.candidate.jsonl"
            path.unlink()
            write_rows(path, [self.review.reference(uid)[2] | {"artifact_version": candidate["artifact_version"]}])
        evidence = self.versions.assess(baseline["artifact_id"], candidate["artifact_id"], payload)
        self.assertTrue(evidence["comparison"]["promotion_eligible"])
        self.versions.activate(candidate["artifact_id"], expected=baseline["artifact_id"])
        self.assertEqual(self.versions.active()["artifact_id"], candidate["artifact_id"])

    def test_disabled_never_dispatched_and_broken_plugin_does_not_block_healthy(self):
        service = EvaluationService(self.batches)
        atomic_json(service.path, {"plugins": {"broken": {"entry": "audit_product.nonexistent:evaluate"}}})
        service.configure({"quality": False})
        with patch("audit_product.services.evaluations.run_plugin", wraps=run_plugin) as dispatch:
            run = service.run()
        self.assertEqual([call.args[0].plugin_id for call in dispatch.call_args_list], ["evidence", "broken"])
        self.assertEqual([(row["plugin_id"], row["calls"], row["status"]) for row in run["plugins"]],
                         [("quality", 0, "disabled"), ("evidence", 1, "succeeded"), ("broken", 1, "failed")])
        self.assertEqual(EvaluationService(self.batches).report(run["eval_id"]), run)
        self.assertEqual(service.run(["evidence"])["plugins"][0]["status"], "succeeded")

    def test_rule_original_supports_multiple_versions(self):
        self.assertEqual({row["rule_version"] for row in self.rules.list_base_rules()}, {"3.0", "3.1"})
        self.rules.import_bytes("other.jsonl", json.dumps(
            {"rule_id": "R005", "version": "4.0", "rule_text": "另一版本原文"}, ensure_ascii=False,
        ).encode())
        versions = {row["rule_version"]: row["rule_text"] for row in self.rules.list_rules()
                    if row["rule_id"] == "R005"}
        self.assertEqual(set(versions), {"3.0", "4.0"})
        self.assertEqual(versions["4.0"], "另一版本原文")

    def test_rule_link_defaults_to_the_exact_version_and_navigation_still_works(self):
        original = next(row["rule_text"] for row in self.rules.list_base_rules() if row["rule_version"] == "3.1")
        with (
            patch.dict(os.environ, {"O2_PRODUCT_DB": str(self.runs.db)}),
            patch.object(BatchExecutor, "start", autospec=True, side_effect=lambda executor: executor),
        ):
            app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"))
            app.query_params.update({"page": "rules", "rule_id": "B001", "rule_version": "3.1"})
            app.run()
            self.assertFalse(app.exception)
            self.assertIn(original, [element.value for element in app.code])
            app.radio[0].set_value("审核工作台").run()
            self.assertFalse(app.exception)
            self.assertEqual(app.main.title[0].value, "审核工作台")


if __name__ == "__main__":
    unittest.main()
