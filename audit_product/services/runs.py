"""Run the fixed public sample with the Agent's build and infer workflows."""

import fcntl
import json
import logging
from functools import partial
from hashlib import sha256
from threading import Thread
from uuid import uuid4

from audit_agent.cli import make_tools
from audit_agent.config import audit_model, pack_root, protocol_directory
from audit_agent.contracts.official_protocol import load_official_tool, write_json, write_rows
from audit_agent.io.rule_artifacts import read_artifact
from audit_agent.io.usage_report import usage_paths
from audit_agent.tools.key_pool import configured_pool
from audit_agent.workflows.build import BuildWorkflow
from audit_agent.workflows.infer import InferWorkflow

from audit_product.services.rules import OFFICIAL_RULES, WORKSPACE
from audit_product.storage import ProductStore, UnitSpec, initialize_schema, open_database


RULE_ID = "R005"
RULE_VERSION = "3.0"
AUDIT_UNIT = "uad647940352aa145a21fec18265ee486"
PACK = pack_root()
SAMPLE_INPUT = PACK / "03_公开开发集" / "inputs" / "audit_inputs.jsonl"
BUILD_CONFIG = PACK / "04_最小对接样例" / "config.json"
DEMO_DIR = WORKSPACE / "audit_product" / "demo_data" / "official" / "current"
LOGGER = logging.getLogger(__name__)


def single_request_tools(policy, events, *, require_key, model):
    """Share a one-call budget across the Agent's remote tools."""
    original = make_tools(policy, events, require_key=require_key)
    remaining = 1

    def limit(name):
        def call(*args, **kwargs):
            nonlocal remaining
            if not remaining:
                raise RuntimeError("single_request_limit")
            remaining -= 1
            if name == "chat":
                kwargs["model"] = model
            return original.call(name, *args, **kwargs)
        return call

    tools = original
    for name in ("chat", "ocr", "analyze_rule"):
        tools = tools.with_tool(name, limit(name))
    return tools


class RunService:
    def __init__(self, db):
        self.db = db
        self.root = db.parent
        self.contracts = load_official_tool(protocol_directory(), "contracts")
        self.path_digest = load_official_tool(protocol_directory(), "artifact_hash").path_digest

    @property
    def mode(self):
        return "live" if configured_pool().available() else "demo"

    def initialize(self):
        with open_database(self.db) as connection:
            initialize_schema(connection)
        try:
            lock = self._acquire_worker()
        except BlockingIOError:
            return
        with lock, open_database(self.db) as connection:
            ProductStore(connection).fail_interrupted_workbench_runs()

    def submit(self):
        """Persist one queued unit and hand its lock to a background thread."""
        mode = self.mode
        try:
            lock = self._acquire_worker()
        except BlockingIOError:
            raise ValueError("已有任务排队或运行，请等待结果") from None

        try:
            batch_id = f"task-{uuid4().hex}"
            folder = self.root / "imports" / batch_id
            rule_path, task_path, config_path = self._snapshot_inputs(folder)
            with open_database(self.db) as connection:
                store = ProductStore(connection)
                store.fail_interrupted_workbench_runs()
                store.create_batch(
                    batch_id, "build", rule_path.relative_to(self.root).as_posix(),
                    self.path_digest(rule_path), [UnitSpec(AUDIT_UNIT, RULE_ID, RULE_VERSION)],
                    workbench_mode=mode,
                )
                attempt_id = store.pending_attempts(batch_id)[0]["attempt_id"]
            worker = Thread(target=self._run, args=(lock, batch_id, attempt_id, mode, rule_path, task_path, config_path),
                            daemon=True, name="o2-workbench")
            worker.start()
        except BaseException:
            lock.close()
            raise
        return batch_id

    def _acquire_worker(self):
        lock = (self.root / "workbench.lock").open("a+b")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            lock.close()
            raise
        return lock

    def _snapshot_inputs(self, folder):
        rule = next((row for row in self.contracts.read_rows(OFFICIAL_RULES, False)
                     if (row["rule_id"], row["version"]) == (RULE_ID, RULE_VERSION)), None)
        task = next((row for row in self.contracts.read_rows(SAMPLE_INPUT, False)
                     if row["audit_unit_id"] == AUDIT_UNIT), None)
        errors = self.contracts.input_errors(task)
        if rule is None or errors or (task["rule_id"], task["rule_version"]) != (RULE_ID, RULE_VERSION):
            raise ValueError("公开审核样例的规则或输入格式不匹配")
        digest = sha256(rule["rule_text"].encode("utf-8")).hexdigest()
        with open_database(self.db) as connection:
            registered = ProductStore(connection).get_rule(RULE_ID, RULE_VERSION)
            if registered is None or registered["content_sha256"] != digest:
                raise ValueError(f"请先导入公开规则 {RULE_ID}@{RULE_VERSION}")

        folder.mkdir(parents=True)
        rule_path, task_path, config_path = folder / "rules.jsonl", folder / "audit_input.jsonl", folder / "config.json"
        write_rows(rule_path, [rule])
        write_rows(task_path, [task])
        config_path.write_bytes(self.contracts.regular_bytes(BUILD_CONFIG))
        for material in task["materials"]:
            relative = material["relative_path"]
            root = SAMPLE_INPUT.parent.resolve()
            source = (root / relative).resolve()
            if not source.is_relative_to(root):
                raise ValueError("公开样例的材料路径越界")
            destination = folder / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(self.contracts.regular_bytes(source))
        return rule_path, task_path, config_path

    def _run(self, lock, batch_id, attempt_id, mode, rule_path, task_path, config_path):
        with lock, open_database(self.db) as connection:
            store = ProductStore(connection)
            token = store.claim_attempt(attempt_id, uuid4().hex)
            if token is None:
                return
            artifact = self.root / "artifacts" / batch_id
            run = self.root / "runs" / batch_id / str(attempt_id) / token
            result_path = run / "result.json"
            result = {}
            error = None
            phase = "build"
            try:
                run.mkdir(parents=True)
                build = BuildWorkflow(self.contracts, self.path_digest, make_tools).run(
                    rule_path, config_path, artifact, model=audit_model() if mode == "live" else None,
                )
                read_artifact(artifact, self.contracts, self.path_digest)
                digest = self.path_digest(artifact)
                store.register_artifact(batch_id, build["artifact_version"],
                                        artifact.relative_to(self.root).as_posix(), digest)
                result["build"] = build | {"artifact_id": batch_id, "sha256": digest}
                phase = "audit"
                if mode == "demo":
                    task = self.contracts.read_rows(task_path, False)[0]
                    result.update(self._demo_audit(task, run))
                else:
                    result.update(self._live_audit(task_path, artifact, run))
                audit = result["audit"]
                if audit["execution_status"] == "error":
                    error = audit["error_code"]
            except Exception as exc:
                LOGGER.exception("Workbench task %s failed during %s", batch_id, phase)
                error = f"{phase}_failed"
                result["error"] = str(exc)[:300] or type(exc).__name__

            reference = None
            try:
                write_json(result_path, result)
                reference = result_path.relative_to(self.root).as_posix()
            except (OSError, ValueError):
                LOGGER.exception("Could not write workbench result file for %s", batch_id)
                error = error or "result_file_failed"
            store.finish_attempt(attempt_id, token, result_ref=reference, error_code=error,
                                 result_json=json.dumps(result, ensure_ascii=False, allow_nan=False))

    def _demo_audit(self, task, run):
        path = DEMO_DIR / "predictions.jsonl"
        matches = [row for row in self.contracts.read_rows(path, False) if row["audit_unit_id"] == AUDIT_UNIT]
        if len(matches) != 1 or self.contracts.prediction_errors(matches[0], task):
            raise ValueError("找不到与审核样例和规则版本匹配的历史结果")
        audit = matches[0]
        usage = [row for row in self.contracts.read_rows(DEMO_DIR / "usage.jsonl", False)
                 if row["audit_unit_id"] == AUDIT_UNIT]
        totals = [row["total_tokens"] for row in usage]
        write_rows(run / "predictions.jsonl", [audit])
        return {
            "audit": audit, "usage": {"calls": len(usage), "tokens": sum(totals) if all(
                value is not None for value in totals
            ) else None},
            "demo_source": path.relative_to(WORKSPACE).as_posix(),
        }

    def _live_audit(self, task_path, artifact, run):
        output = run / "predictions.jsonl"
        tools = partial(single_request_tools, model=audit_model())
        prediction, = InferWorkflow(self.contracts, self.path_digest, tools).run(
            task_path, artifact, output, routing="image",
        )
        usage_path, _ = usage_paths(output)
        report = self.contracts.strict_loads(usage_path.read_text(encoding="utf-8"))
        return {"audit": prediction, "usage": {
            "calls": report["calls"], "tokens": report["tokens"]["total"],
            "latency_ms": report["latency_ms"]["total"],
        }}

    def list_runs(self):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).list_workbench_runs()]

    def result(self, attempt_id):
        with open_database(self.db) as connection:
            row = ProductStore(connection).get_attempt(attempt_id)
        return json.loads(row["result_json"]) if row and row["result_json"] else {}
