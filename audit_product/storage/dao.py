"""Persist the rule catalogue, version bindings and unit-level job state."""

import re
from dataclasses import dataclass
from uuid import uuid4

from .db import write_transaction


@dataclass(frozen=True)
class UnitSpec:
    unit_key: str
    rule_id: str
    rule_version: str


def _digest(value):
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Expected a lowercase SHA-256 digest")
    return value


class ProductStore:
    def __init__(self, connection):
        self.connection = connection

    def schema_version(self):
        return self.connection.execute("PRAGMA user_version").fetchone()[0]

    def register_rule(self, rule_id, rule_version, source_path, source_line, content_sha256):
        """Return True on insert and False on identical re-import."""
        with write_transaction(self.connection):
            return self._register_rule(rule_id, rule_version, source_path, source_line, content_sha256)

    def _register_rule(self, rule_id, rule_version, source_path, source_line, content_sha256):
        digest = _digest(content_sha256)
        existing = self.get_rule(rule_id, rule_version)
        if existing:
            if existing["content_sha256"] != digest:
                raise ValueError(f"Conflicting text for {rule_id}@{rule_version}")
            return False
        self.connection.execute(
            "INSERT INTO rule_versions VALUES (?, ?, ?, ?, ?)",
            (rule_id, rule_version, source_path, source_line, digest),
        )
        return True

    def get_rule(self, rule_id, rule_version):
        return self.connection.execute(
            "SELECT * FROM rule_versions WHERE rule_id = ? AND rule_version = ?",
            (rule_id, rule_version),
        ).fetchone()

    def list_rules(self):
        return self.connection.execute(
            "SELECT * FROM rule_versions ORDER BY rule_id, rule_version"
        ).fetchall()

    def create_import(self, import_id, source_path, source_sha256, *, source_name=None):
        self.connection.execute(
            """INSERT INTO import_batches (import_id, source_path, source_sha256, source_name)
               VALUES (?, ?, ?, ?)""",
            (import_id, source_path, _digest(source_sha256), source_name),
        )

    def get_import(self, import_id):
        return self.connection.execute(
            "SELECT * FROM import_batches WHERE import_id = ?", (import_id,)
        ).fetchone()

    def import_rules(self, import_id, source_path, source_sha256, source_name, rules, bad_rules):
        """Commit the import, accepted versions, and bad rows together."""
        with write_transaction(self.connection):
            if self.get_import(import_id):
                return None
            self.create_import(import_id, source_path, source_sha256, source_name=source_name)
            inserted = duplicates = 0
            for line, rule_id, version, digest in rules:
                existing = self.get_rule(rule_id, version)
                if existing and existing["content_sha256"] != digest:
                    first_import = self.connection.execute(
                        "SELECT source_name FROM import_batches WHERE source_path = ? LIMIT 1",
                        (existing["source_path"],),
                    ).fetchone()
                    source = (first_import["source_name"] if first_import else None) or existing["source_path"]
                    self.record_bad_rule(
                        import_id, line, "rule_conflict",
                        f"{rule_id}@{version} 原文与已登记版本不同（{source} 第 {existing['source_line']} 行）",
                    )
                elif self._register_rule(rule_id, version, source_path, line, digest):
                    inserted += 1
                else:
                    duplicates += 1
            for line, code, detail in bad_rules:
                self.record_bad_rule(import_id, line, code, detail)
            return inserted, duplicates

    def list_imports(self):
        return self.connection.execute(
            """SELECT i.*, (SELECT COUNT(*) FROM bad_rules WHERE import_id = i.import_id) AS bad_count
               FROM import_batches AS i ORDER BY i.rowid DESC"""
        ).fetchall()

    def record_bad_rule(self, import_id, source_line, error_code, detail):
        self.connection.execute(
            """INSERT INTO bad_rules (import_id, source_line, error_code, detail) VALUES (?, ?, ?, ?)
               ON CONFLICT (import_id, source_line, error_code) DO NOTHING""",
            (import_id, source_line, error_code, detail),
        )

    def list_bad_rules(self, import_id):
        return self.connection.execute(
            "SELECT * FROM bad_rules WHERE import_id = ? ORDER BY source_line, error_code",
            (import_id,),
        ).fetchall()

    def register_artifact(self, artifact_id, artifact_version, directory, sha256, *, parent_artifact_id=None):
        """Index an already validated, frozen directory."""
        self.connection.execute(
            """INSERT INTO artifacts (artifact_id, artifact_version, directory, sha256, parent_artifact_id)
               VALUES (?, ?, ?, ?, ?)""",
            (artifact_id, artifact_version, directory, _digest(sha256), parent_artifact_id),
        )

    def get_pointer(self, name):
        return self.connection.execute(
            "SELECT artifacts.* FROM version_pointers JOIN artifacts USING (artifact_id) WHERE name = ?",
            (name,),
        ).fetchone()

    def get_artifact(self, artifact_id):
        return self.connection.execute(
            "SELECT * FROM artifacts WHERE artifact_id = ?", (artifact_id,),
        ).fetchone()

    def version_history(self, name):
        return self.connection.execute(
            """SELECT e.*, a.artifact_version, a.sha256 FROM version_events AS e
               JOIN artifacts AS a ON a.artifact_id = e.artifact_id
               WHERE pointer_name = ? ORDER BY event_id DESC""", (name,),
        ).fetchall()

    def activate(self, name, artifact_id, *, expected_artifact_id):
        """Move a pointer after the caller validates the candidate and its eligibility."""
        return self._move_pointer(name, artifact_id, expected_artifact_id, "activate")

    def rollback(self, name, artifact_id, *, expected_artifact_id):
        """Restore a previously active artifact for the same pointer."""
        return self._move_pointer(name, artifact_id, expected_artifact_id, "rollback")

    def _move_pointer(self, name, artifact_id, expected_artifact_id, action):
        if not name or not artifact_id:
            raise ValueError("A pointer name and artifact ID are required")
        with write_transaction(self.connection):
            pointer = self.get_pointer(name)
            current = pointer["artifact_id"] if pointer else None
            if current != expected_artifact_id:
                raise ValueError(f"Pointer {name!r} changed to {current!r}")
            if current == artifact_id:
                return False
            if action == "rollback" and not self.connection.execute(
                "SELECT 1 FROM version_events WHERE pointer_name = ? AND artifact_id = ? LIMIT 1",
                (name, artifact_id),
            ).fetchone():
                raise ValueError(f"Artifact {artifact_id!r} was never active on {name!r}")
            self.connection.execute(
                """INSERT INTO version_pointers (name, artifact_id) VALUES (?, ?)
                   ON CONFLICT (name) DO UPDATE
                   SET artifact_id = excluded.artifact_id, updated_at = CURRENT_TIMESTAMP""",
                (name, artifact_id),
            )
            self.connection.execute(
                """INSERT INTO version_events (pointer_name, action, previous_artifact_id, artifact_id)
                   VALUES (?, ?, ?, ?)""",
                (name, action, current, artifact_id),
            )
            return True

    def create_batch(self, batch_id, kind, input_path, input_sha256, units, *,
                     pointer_name="active", workbench_mode=None, execution_mode=None,
                     expected_artifact_id=None):
        """Freeze membership and enqueue one attempt per unit in input order."""
        if kind not in ("build", "infer"):
            raise ValueError(f"Unsupported batch kind {kind!r}")
        rows = [
            (batch_id, unit.unit_key, position, unit.rule_id, unit.rule_version)
            for position, unit in enumerate(units)
        ]
        if not rows:
            raise ValueError("A batch must contain at least one unit")
        digest = _digest(input_sha256)
        with write_transaction(self.connection):
            artifact_id = None
            if kind == "infer":
                pointer = self.get_pointer(pointer_name)
                if pointer is None:
                    raise ValueError(f"No active artifact on {pointer_name!r}")
                artifact_id = pointer["artifact_id"]
                if expected_artifact_id is not None and artifact_id != expected_artifact_id:
                    raise ValueError("活动版本已切换，请核对版本后重新提交")
            self.connection.execute(
                """INSERT INTO batches (batch_id, kind, input_path, input_sha256, artifact_id,
                                        workbench_mode, execution_mode)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (batch_id, kind, input_path, digest, artifact_id, workbench_mode, execution_mode),
            )
            self.connection.executemany(
                """INSERT INTO batch_units (batch_id, unit_key, position, rule_id, rule_version)
                   VALUES (?, ?, ?, ?, ?)""",
                rows,
            )
            self.connection.execute(
                """INSERT INTO attempts (batch_id, unit_key, attempt_no)
                   SELECT batch_id, unit_key, 1 FROM batch_units WHERE batch_id = ? ORDER BY position""",
                (batch_id,),
            )

    def get_batch(self, batch_id):
        return self.connection.execute(
            """SELECT batches.*, artifacts.artifact_version, artifacts.directory AS artifact_directory,
                      artifacts.sha256 AS artifact_sha256
               FROM batches LEFT JOIN artifacts USING (artifact_id) WHERE batch_id = ?""",
            (batch_id,),
        ).fetchone()

    def get_attempt(self, attempt_id):
        return self.connection.execute(
            "SELECT * FROM attempts WHERE attempt_id = ?", (attempt_id,)
        ).fetchone()

    def execution_batches(self, *, pending=False):
        condition = """AND EXISTS (SELECT 1 FROM attempts AS a WHERE a.batch_id = b.batch_id
                                    AND a.status IN ('queued', 'running'))""" if pending else ""
        return self.connection.execute(
            f"""SELECT b.*, a.artifact_version, a.sha256 AS artifact_sha256
                FROM batches AS b LEFT JOIN artifacts AS a USING (artifact_id)
                WHERE b.execution_mode IS NOT NULL {condition}
                ORDER BY b.rowid {'ASC' if pending else 'DESC'}""",
        ).fetchall()

    def running_workers(self, batch_id):
        return self.connection.execute(
            "SELECT DISTINCT worker_id FROM attempts WHERE batch_id = ? AND status = 'running'",
            (batch_id,),
        ).fetchall()

    def attempt_history(self, batch_id, unit_key):
        return self.connection.execute(
            "SELECT * FROM attempts WHERE batch_id = ? AND unit_key = ? ORDER BY attempt_no",
            (batch_id, unit_key),
        ).fetchall()

    def attempt_results(self, batch_id):
        return [row["result_json"] for row in self.connection.execute(
            "SELECT result_json FROM attempts WHERE batch_id = ? AND result_json IS NOT NULL", (batch_id,)
        )]

    def pending_attempts(self, batch_id):
        return self.connection.execute(
            """SELECT a.* FROM attempts AS a JOIN batch_units AS u USING (batch_id, unit_key)
               WHERE a.batch_id = ? AND a.status = 'queued' ORDER BY u.position""",
            (batch_id,),
        ).fetchall()

    def claim_attempt(self, attempt_id, worker_id):
        """Return a fresh claim token, or None if the attempt was already claimed or ended."""
        if not worker_id:
            raise ValueError("A worker ID is required")
        token = uuid4().hex
        updated = self.connection.execute(
            """UPDATE attempts
               SET status = 'running', worker_id = ?, claim_token = ?, started_at = CURRENT_TIMESTAMP
               WHERE attempt_id = ? AND status = 'queued'""",
            (worker_id, token, attempt_id),
        )
        return token if updated.rowcount else None

    def finish_attempt(self, attempt_id, claim_token, *, result_ref=None, error_code=None, result_json=None):
        """Commit a finished claim. A failed execution may have an official error output."""
        if not error_code and not result_ref:
            raise ValueError("A result reference or error code is required")
        updated = self.connection.execute(
            """UPDATE attempts SET status = ?, result_ref = ?, error_code = ?, result_json = ?, claim_token = NULL,
                                   finished_at = CURRENT_TIMESTAMP
               WHERE attempt_id = ? AND status = 'running' AND claim_token = ?""",
            ("failed" if error_code else "succeeded", result_ref or None, error_code or None,
             result_json, attempt_id, claim_token),
        )
        return bool(updated.rowcount)

    def list_workbench_runs(self):
        """Return workbench tasks in submission order, newest first."""
        return self.connection.execute(
            """SELECT b.workbench_mode, u.rule_id, u.rule_version,
                      a.attempt_id, a.batch_id, a.unit_key, a.status, a.error_code,
                      a.created_at, a.started_at, a.finished_at
               FROM batches AS b JOIN batch_units AS u USING (batch_id)
               JOIN attempts AS a USING (batch_id, unit_key)
               WHERE b.workbench_mode IS NOT NULL ORDER BY a.attempt_id DESC"""
        ).fetchall()

    def fail_interrupted_workbench_runs(self):
        """Finalize unfinished tasks after the caller obtains the workbench worker lock."""
        self.connection.execute(
            """UPDATE attempts
               SET status = 'failed', worker_id = COALESCE(worker_id, 'workbench-interrupted'),
                   claim_token = NULL, started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                   finished_at = CURRENT_TIMESTAMP, error_code = 'workbench_interrupted'
               WHERE status IN ('queued', 'running') AND EXISTS (
                   SELECT 1 FROM batches AS b WHERE b.batch_id = attempts.batch_id
                   AND b.workbench_mode IS NOT NULL
               )"""
        )

    def retry_attempt(self, failed_attempt_id):
        """Create one successor per failed attempt, even for repeated requests."""
        with write_transaction(self.connection):
            failed = self.get_attempt(failed_attempt_id)
            if not failed or failed["status"] != "failed":
                raise ValueError("Only a failed attempt can be retried")
            successor = self.connection.execute(
                "SELECT attempt_id FROM attempts WHERE retry_of = ?", (failed_attempt_id,)
            ).fetchone()
            if successor:
                return successor["attempt_id"]
            inserted = self.connection.execute(
                """INSERT INTO attempts (batch_id, unit_key, attempt_no, retry_of) VALUES (?, ?, ?, ?)""",
                (failed["batch_id"], failed["unit_key"], failed["attempt_no"] + 1, failed_attempt_id),
            )
            return inserted.lastrowid

    def recover_batch(self, batch_id, *, dead_worker_id):
        """Requeue work owned by a confirmed stopped worker and return only pending work."""
        if not dead_worker_id:
            raise ValueError("The stopped worker ID is required")
        with write_transaction(self.connection):
            self.connection.execute(
                """UPDATE attempts SET status = 'queued', worker_id = NULL, claim_token = NULL,
                                       started_at = NULL, recovery_count = recovery_count + 1,
                                       recovered_at = CURRENT_TIMESTAMP
                   WHERE batch_id = ? AND status = 'running' AND worker_id = ?""",
                (batch_id, dead_worker_id),
            )
            return self.pending_attempts(batch_id)

    def batch_snapshot(self, batch_id):
        """Return one row per frozen unit and its latest attempt in input order."""
        return self.connection.execute(
            """SELECT u.position, u.rule_id, u.rule_version, a.*
               FROM batch_units AS u JOIN attempts AS a USING (batch_id, unit_key)
               WHERE u.batch_id = ? AND a.attempt_no = (
                   SELECT MAX(n.attempt_no) FROM attempts AS n
                   WHERE n.batch_id = u.batch_id AND n.unit_key = u.unit_key
               )
               ORDER BY u.position""",
            (batch_id,),
        ).fetchall()

    def record_export(self, export_id, batch_id, directory, manifest_sha256):
        """Register a published snapshot, allowing the same publication to be replayed."""
        snapshot = (batch_id, directory, _digest(manifest_sha256))
        with write_transaction(self.connection):
            existing = self.connection.execute(
                "SELECT batch_id, directory, manifest_sha256 FROM batch_exports WHERE export_id = ?",
                (export_id,),
            ).fetchone()
            if existing:
                if tuple(existing) != snapshot:
                    raise ValueError(f"Conflicting snapshot for export {export_id!r}")
                return False
            self.connection.execute(
                """INSERT INTO batch_exports (export_id, batch_id, directory, manifest_sha256)
                   VALUES (?, ?, ?, ?)""",
                (export_id, *snapshot),
            )
            return True

    def get_export(self, export_id):
        return self.connection.execute(
            "SELECT * FROM batch_exports WHERE export_id = ?", (export_id,),
        ).fetchone()

    def list_exports(self, batch_id):
        return self.connection.execute(
            "SELECT * FROM batch_exports WHERE batch_id = ? ORDER BY rowid DESC", (batch_id,),
        ).fetchall()

    def summary(self):
        """Return counts and active pointers for the status display."""
        rows = self.connection.execute(
            """SELECT 'rules' AS name, COUNT(*) AS count FROM rule_versions
               UNION ALL SELECT 'bad_rules', COUNT(*) FROM bad_rules
               UNION ALL SELECT 'batches', COUNT(*) FROM batches
               UNION ALL SELECT 'artifacts', COUNT(*) FROM artifacts
               UNION ALL SELECT 'exports', COUNT(*) FROM batch_exports
               UNION ALL SELECT 'attempts_' || status, COUNT(*) FROM attempts GROUP BY status"""
        )
        counts = {f"attempts_{status}": 0 for status in ("queued", "running", "succeeded", "failed")}
        counts.update((row["name"], row["count"]) for row in rows)
        pointers = self.connection.execute(
            """SELECT p.name, a.artifact_id, a.artifact_version, a.sha256
               FROM version_pointers AS p JOIN artifacts AS a USING (artifact_id) ORDER BY p.name"""
        )
        return {"counts": counts, "pointers": [dict(row) for row in pointers]}
