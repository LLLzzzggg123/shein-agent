import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from audit_product.storage import ProductStore, UnitSpec, initialize_schema, open_database
from audit_product.tests.support import enter


SHA_A = "a" * 64
SHA_B = "b" * 64
ROOT = Path(__file__).resolve().parents[2]


class StorageTest(unittest.TestCase):
    def setUp(self):
        temporary = enter(self, tempfile.TemporaryDirectory())
        self.db = Path(temporary) / "product.sqlite"
        self.connection = enter(self, open_database(self.db))
        self.schema_version = initialize_schema(self.connection)
        self.store = ProductStore(self.connection)

    def create_batch(self, *keys, batch_id="batch", kind="build"):
        self.store.register_rule("R001", "3.0", "imports/rules.jsonl", 1, SHA_A)
        units = [UnitSpec(key, "R001", "3.0") for key in keys]
        self.store.create_batch(batch_id, kind, "imports/input.jsonl", SHA_A, units)
        return self.store.pending_attempts(batch_id)

    def test_schema_initialization_is_idempotent(self):
        tables = {row[0] for row in self.connection.execute(
            "SELECT name FROM sqlite_schema WHERE type = 'table'"
        )}
        self.assertEqual(tables, {
            "rule_versions", "import_batches", "bad_rules", "artifacts", "version_pointers",
            "version_events", "batches", "batch_units", "attempts", "batch_exports",
        })
        self.assertEqual(self.connection.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(self.connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.create_batch("one")
        with open_database(self.db) as reopened:
            self.assertEqual(initialize_schema(reopened), self.schema_version)
            self.assertEqual(len(ProductStore(reopened).pending_attempts("batch")), 1)
            self.assertEqual(reopened.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(reopened.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_migration_preserves_data_from_version_one(self):
        old_db = self.db.with_name("old.sqlite")
        with open_database(old_db) as connection:
            with patch("audit_product.storage.db.MIGRATIONS", ("001_initial.sql",)):
                self.assertEqual(initialize_schema(connection), 1)
            store = ProductStore(connection)
            store.register_rule("R001", "3.0", "imports/rules.jsonl", 1, SHA_A)
            self.assertEqual(initialize_schema(connection), self.schema_version)
            self.assertEqual(store.list_rules()[0]["content_sha256"], SHA_A)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM batch_exports").fetchone()[0], 0)

    def test_concurrent_initialization_enables_wal_for_all_callers(self):
        fresh = self.db.with_name("concurrent.sqlite")
        barrier = Barrier(8)

        def initialize():
            with open_database(fresh) as connection:
                barrier.wait(timeout=5)
                return initialize_schema(connection), connection.execute("PRAGMA journal_mode").fetchone()[0]

        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(initialize) for _ in range(8)]
            self.assertEqual([future.result(timeout=10) for future in futures], [(self.schema_version, "wal")] * 8)

    def test_pointer_rollback_preserves_pinned_batch_versions(self):
        self.assertIsNone(self.store.get_pointer("active"))
        with self.assertRaisesRegex(ValueError, "No active artifact"):
            self.create_batch("one", kind="infer")
        self.store.register_artifact("base", "audit-base", "artifacts/base", SHA_A)
        self.store.register_artifact("candidate", "audit-next", "artifacts/next", SHA_B, parent_artifact_id="base")
        self.assertTrue(self.store.activate("active", "base", expected_artifact_id=None))
        self.create_batch("one", batch_id="before", kind="infer")
        self.assertTrue(self.store.activate("active", "candidate", expected_artifact_id="base"))
        self.create_batch("one", batch_id="after", kind="infer")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.store.rollback("active", "base", expected_artifact_id="base")
        self.assertTrue(self.store.rollback("active", "base", expected_artifact_id="candidate"))
        self.assertFalse(self.store.activate("active", "base", expected_artifact_id="base"))
        with open_database(self.db) as reopened:
            store = ProductStore(reopened)
            self.assertEqual(store.get_pointer("active")["sha256"], SHA_A)
            self.assertEqual(store.get_batch("before")["artifact_sha256"], SHA_A)
            self.assertEqual(store.get_batch("after")["artifact_sha256"], SHA_B)
            events = reopened.execute("SELECT action FROM version_events ORDER BY event_id").fetchall()
            self.assertEqual([event[0] for event in events], ["activate", "activate", "rollback"])

    def test_retry_allocates_one_successor_and_keeps_failed_attempt(self):
        attempt_id = self.create_batch("one")[0]["attempt_id"]
        token = self.store.claim_attempt(attempt_id, "worker-one")
        self.assertIsNone(self.store.claim_attempt(attempt_id, "worker-two"))
        self.assertTrue(self.store.finish_attempt(
            attempt_id, token, result_ref="runs/error.jsonl", error_code="model_timeout"
        ))

        barrier = Barrier(2)

        def retry():
            with open_database(self.db) as connection:
                barrier.wait(timeout=5)
                return ProductStore(connection).retry_attempt(attempt_id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(retry) for _ in range(2)]
            retry_ids = [future.result(timeout=10) for future in futures]

        self.assertEqual(retry_ids[0], retry_ids[1])
        self.assertNotEqual(retry_ids[0], attempt_id)
        old = self.store.get_attempt(attempt_id)
        current = self.store.get_attempt(retry_ids[0])
        self.assertEqual((old["status"], old["result_ref"]), ("failed", "runs/error.jsonl"))
        self.assertEqual((current["status"], current["attempt_no"], current["retry_of"]), ("queued", 2, attempt_id))
        self.assertEqual(len(self.store.batch_snapshot("batch")), 1)
        self.assertEqual(self.store.batch_snapshot("batch")[0]["attempt_id"], retry_ids[0])

    def test_recovery_skips_terminal_and_live_claims_and_fences_stale_results(self):
        attempts = self.create_batch("done", "crashed", "new", "failed", "elsewhere")
        done, crashed, new, failed, elsewhere = [row["attempt_id"] for row in attempts]
        done_token = self.store.claim_attempt(done, "dead-worker")
        self.assertTrue(self.store.finish_attempt(done, done_token, result_ref="runs/done.jsonl"))
        stale_token = self.store.claim_attempt(crashed, "dead-worker")
        failed_token = self.store.claim_attempt(failed, "dead-worker")
        self.assertTrue(self.store.finish_attempt(failed, failed_token, error_code="failed"))
        self.store.claim_attempt(elsewhere, "live-worker")

        with open_database(self.db) as reopened:
            store = ProductStore(reopened)
            resumed = store.recover_batch("batch", dead_worker_id="dead-worker")
            self.assertEqual([row["attempt_id"] for row in resumed], [crashed, new])
            self.assertEqual(resumed[0]["recovery_count"], 1)
            self.assertIsNotNone(resumed[0]["recovered_at"])
            store.recover_batch("batch", dead_worker_id="dead-worker")
            self.assertEqual(store.get_attempt(crashed)["recovery_count"], 1)
            recovered_token = store.claim_attempt(crashed, "new-worker")
            self.assertNotEqual(stale_token, recovered_token)
            self.assertFalse(store.finish_attempt(crashed, stale_token, result_ref="runs/stale.jsonl"))
            self.assertTrue(store.finish_attempt(crashed, recovered_token, result_ref="runs/recovered.jsonl"))
            self.assertEqual(store.get_attempt(done)["result_ref"], "runs/done.jsonl")
            self.assertEqual(store.get_attempt(failed)["status"], "failed")
            self.assertEqual(store.get_attempt(elsewhere)["worker_id"], "live-worker")

    def test_bad_rules_stay_visible_alongside_valid_rules(self):
        self.store.create_import("import", "imports/rules.jsonl", SHA_B)
        self.assertTrue(self.store.register_rule("R001", "3.0", "imports/rules.jsonl", 1, SHA_A))
        self.assertFalse(self.store.register_rule("R001", "3.0", "imports/copy.jsonl", 2, SHA_A))
        with self.assertRaisesRegex(ValueError, "Conflicting text"):
            self.store.register_rule("R001", "3.0", "imports/rules.jsonl", 9, SHA_B)
        self.store.record_bad_rule("import", 9, "rule_conflict", "R001@3.0")
        self.store.record_bad_rule("import", 9, "rule_conflict", "R001@3.0")
        self.assertEqual(len(self.store.list_rules()), 1)
        bad = self.store.list_bad_rules("import")
        self.assertEqual([(row["source_line"], row["error_code"]) for row in bad], [(9, "rule_conflict")])

    def test_duplicate_unit_rolls_back_whole_batch(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.create_batch("dup", "dup")
        self.assertIsNone(self.store.get_batch("batch"))
        self.assertEqual(self.store.pending_attempts("batch"), [])

    def test_export_snapshot_keeps_failed_and_pending_units_in_order(self):
        first, _ = self.create_batch("z-first", "a-second")
        token = self.store.claim_attempt(first["attempt_id"], "worker")
        self.store.finish_attempt(first["attempt_id"], token, error_code="unavailable")
        self.assertEqual(
            [(row["unit_key"], row["status"]) for row in self.store.batch_snapshot("batch")],
            [("z-first", "failed"), ("a-second", "queued")],
        )
        self.assertTrue(self.store.record_export("first-export", "batch", "exports/first", SHA_A))
        self.assertFalse(self.store.record_export("first-export", "batch", "exports/first", SHA_A))
        with self.assertRaisesRegex(ValueError, "Conflicting snapshot"):
            self.store.record_export("first-export", "batch", "exports/first", SHA_B)

    def test_cli_displays_persisted_summary(self):
        self.create_batch("one")
        completed = subprocess.run(
            [sys.executable, "-m", "audit_product", "--db", str(self.db)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        summary = json.loads(completed.stdout)
        self.assertEqual(summary["schema_version"], self.schema_version)
        self.assertEqual(summary["journal_mode"], "wal")
        self.assertEqual(summary["counts"]["attempts_queued"], 1)


if __name__ == "__main__":
    unittest.main()
