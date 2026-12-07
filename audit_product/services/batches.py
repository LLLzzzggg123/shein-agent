"""Freeze submitted inputs and execute one persisted claim at a time."""

import json
import logging
from collections import Counter
from hashlib import sha256
from shutil import rmtree
from uuid import uuid4

from audit_agent.cli import make_tools
from audit_agent.config import audit_model
from audit_agent.contracts.official_protocol import write_json, write_rows
from audit_agent.io.rule_artifacts import read_artifact
from audit_agent.workflows.build import BuildWorkflow

from audit_product.services.rules import OFFICIAL_RULES, WORKSPACE
from audit_product.services.runs import BUILD_CONFIG, DEMO_DIR, SAMPLE_INPUT
from audit_product.services.snapshots import local_path
from audit_product.storage import ProductStore, UnitSpec, open_database
from audit_product.storage.db import write_transaction


LOGGER = logging.getLogger(__name__)
PUBLIC_REFERENCE = SAMPLE_INPUT.parent.parent / "reference_predictions.jsonl"
PUBLIC_GOLD = SAMPLE_INPUT.parent.parent / "references" / "audit_gold.jsonl"
HISTORICAL_ARTIFACT = DEMO_DIR.parent.parent / "current" / "artifact"


def rule_key(row):
    return f"{row['rule_id']}@{row['rule_version']}"


def public_examples(contracts):
    """Use the first usable public case per rule version, preferring completed replay."""
    history = {row["audit_unit_id"]: row
               for row in contracts.read_rows(DEMO_DIR / "predictions.jsonl", False)}
    examples = {}
    for task in contracts.read_rows(SAMPLE_INPUT, False):
        prediction = history.get(task["audit_unit_id"])
        rank = 0 if prediction is None or contracts.prediction_errors(prediction, task) else (
            2 if prediction["execution_status"] == "completed" else 1
        )
        key = rule_key(task)
        if key not in examples or rank > examples[key][0]:
            examples[key] = (rank, task)
    return {key: task for key, (_, task) in examples.items()}


def snapshot_materials(contracts, task, folder):
    for material in task["materials"]:
        relative = material["relative_path"]
        if not contracts.safe_relative(relative):
            raise ValueError(f"材料路径无效 {relative}")
        source = local_path(SAMPLE_INPUT.parent, relative)
        destination = local_path(folder, relative)
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(contracts.regular_bytes(source))


class BatchService:
    def __init__(self, runs):
        self.runs = runs
        self.db, self.root = runs.db, runs.root
        self.contracts, self.path_digest = runs.contracts, runs.path_digest

    def rule_options(self):
        return {f"{row['rule_id']}@{row['version']}": row
                for row in self.contracts.read_rows(OFFICIAL_RULES, False)}

    def estimate_calls(self, keys):
        examples = public_examples(self.contracts)
        return sum(key in examples for key in keys)

    def _overrides(self, raw, selected):
        overrides = {}
        if raw is None:
            return overrides
        if len(raw) > self.contracts.MAX_FILE_BYTES:
            raise ValueError("验收规则记录超过文件大小上限")
        for number, line in enumerate(raw.splitlines(), 1):
            if not line.strip():
                continue
            try:
                if len(line) > self.contracts.MAX_LINE_BYTES:
                    raise ValueError("单行超过大小上限")
                row = self.contracts.strict_loads(line.decode("utf-8"))
                key = f"{row['rule_id']}@{row['version']}"
                if key not in selected:
                    raise ValueError(f"{key} 不在所选规则中")
                if key in overrides:
                    raise ValueError(f"{key} 重复")
                overrides[key] = row
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError(f"验收规则第 {number} 行无法指派 · {error}。请修正编号与版本后重新提交。") from error
        return overrides

    def submit_build(self, keys, *, confirmed_calls=None, overrides=None):
        official = self.rule_options()
        selected = self._select(keys, official)
        examples = public_examples(self.contracts)
        mode = self._authorize(selected, examples, confirmed_calls)
        entered = self._overrides(overrides, selected)
        members = []
        for key in selected:
            rule = official[key]
            members.append({
                "unit_key": key, "rule_id": rule["rule_id"], "rule_version": rule["version"],
                "rule": entered.get(key, rule), "task": examples.get(key),
            })
        return self._submit("build", mode, members)

    def submit_infer(self, keys, *, expected_artifact_id, confirmed_calls=None):
        if not expected_artifact_id:
            raise ValueError("请先激活版本")
        if expected_artifact_id.startswith("demo-") and self.runs.mode == "live":
            raise ValueError("演示版本只允许在演示数据模式下运行，请激活正式版本")
        with open_database(self.db) as connection:
            artifact = ProductStore(connection).get_artifact(expected_artifact_id)
        if artifact is None:
            raise ValueError("产物已不可用，请刷新版本中心")
        directory = local_path(self.root, artifact["directory"])
        policy = read_artifact(directory, self.contracts, self.path_digest)
        if self.path_digest(directory) != artifact["sha256"] or policy["artifact_version"] != artifact["artifact_version"]:
            raise ValueError("活动产物的版本或哈希校验失败")
        examples = public_examples(self.contracts)
        available = {key: task for key, task in examples.items() if key in policy["rules"]}
        selected = self._select(keys, available)
        for key in selected:
            self._validate_rule(available[key], {"rule_text": policy["rules"][key]})
        mode = self._authorize(selected, examples, confirmed_calls)
        members = [{"unit_key": available[key]["audit_unit_id"], "rule_id": available[key]["rule_id"],
                    "rule_version": available[key]["rule_version"], "task": available[key]} for key in selected]
        return self._submit("infer", mode, members, expected_artifact_id=expected_artifact_id)

    @staticmethod
    def _select(keys, available):
        selected = set(keys)
        if not selected or not selected <= available.keys():
            raise ValueError("请选择至少一个可用规则版本")
        return sorted(selected)

    def _authorize(self, selected, examples, confirmed_calls):
        mode = self.runs.mode
        expected = sum(key in examples for key in selected)
        if mode == "live" and confirmed_calls != expected:
            raise ValueError(f"请确认最多 {expected} 次千问请求后提交")
        return mode

    def _submit(self, kind, mode, members, *, expected_artifact_id=None):
        batch_id = f"{kind}-{uuid4().hex}"
        folder = self.root / "imports" / batch_id
        folder.mkdir(parents=True)
        config = folder / "config.json"
        manifest = folder / "batch.json"
        try:
            config.write_bytes(self.contracts.regular_bytes(BUILD_CONFIG))
            for member in members:
                if (task := member["task"]) is not None:
                    errors = self.contracts.input_errors(task)
                    if errors or rule_key(task) != rule_key(member):
                        raise ValueError(f"审核输入与规则不匹配 · {member['unit_key']} · {errors}")
                    snapshot_materials(self.contracts, task, folder)
            write_json(manifest, {"units": members})
            digest = self.path_digest(folder)
            units = [UnitSpec(row["unit_key"], row["rule_id"], row["rule_version"]) for row in members]
            with open_database(self.db) as connection:
                ProductStore(connection).create_batch(
                    batch_id, kind, manifest.relative_to(self.root).as_posix(), digest, units,
                    execution_mode=mode, expected_artifact_id=expected_artifact_id,
                )
        except Exception:
            rmtree(folder)
            raise
        return batch_id

    def list_batches(self):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).execution_batches()]

    def batch(self, batch_id):
        with open_database(self.db) as connection:
            result = ProductStore(connection).get_batch(batch_id)
        if result is None:
            raise ValueError(f"找不到批次 {batch_id}，请重新选择。")
        return dict(result)

    def snapshot(self, batch_id):
        with open_database(self.db) as connection:
            return [self._result(row) for row in ProductStore(connection).batch_snapshot(batch_id)]

    def history(self, batch_id, unit_key):
        with open_database(self.db) as connection:
            return [self._result(row) for row in ProductStore(connection).attempt_history(batch_id, unit_key)]

    def model_usage(self, batch_id):
        with open_database(self.db) as connection:
            results = ProductStore(connection).attempt_results(batch_id)
        return total_model_usage(json.loads(raw).get("usage") for raw in results)

    @staticmethod
    def _result(row):
        row = dict(row)
        raw = row.pop("result_json")
        return row | {"result": json.loads(raw) if raw else {}}

    def retry(self, attempt_id, *, confirmed=False):
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            attempt = store.get_attempt(attempt_id)
            batch = store.get_batch(attempt["batch_id"]) if attempt else None
            if batch is None or batch["execution_mode"] is None:
                raise ValueError("请选择批次中的失败尝试")
            if batch["execution_mode"] == "live" and (self.runs.mode != "live" or not confirmed):
                raise ValueError("重试真实审核前请确认调用额度并检查环境变量")
            return store.retry_attempt(attempt_id)

    def read_members(self, batch, *, verify=False):
        path = local_path(self.root, batch["input_path"])
        if verify and self.path_digest(path.parent) != batch["input_sha256"]:
            raise ValueError("批次输入快照哈希不一致")
        payload = self.contracts.strict_loads(self.contracts.regular_bytes(path).decode("utf-8"))
        return {member["unit_key"]: member for member in payload["units"]}

    def execute(self, batch, attempt, token, members, *, input_error=None):
        batch_id, attempt_id = batch["batch_id"], attempt["attempt_id"]
        run = self.root / "runs" / batch_id / str(attempt_id) / token
        result_path = run / "result.json"
        result, artifact, error = {}, None, None
        phase = "input"
        try:
            run.mkdir(parents=True)
            if input_error is not None:
                raise input_error
            member = members[attempt["unit_key"]]
            task = member["task"]
            if batch["kind"] == "build":
                phase = "rule"
                rule = member["rule"]
                self._validate_rule(member, rule)
                phase = "build"
                artifact = self._build(batch, attempt_id, token, run, rule)
                result["build"] = artifact
            else:
                artifact = {"artifact_id": batch["artifact_id"], "artifact_version": batch["artifact_version"],
                            "sha256": batch["artifact_sha256"], "directory": batch["artifact_directory"]}
            if task is not None:
                phase = "audit"
                if batch["execution_mode"] == "demo":
                    result.update(self._replay(task))
                else:
                    result.update(self._audit(batch, task, artifact, run))
                audit = result.get("audit")
                if audit and audit["execution_status"] == "error":
                    error = audit["error_code"]
                    result["error"] = audit["reason"]
            else:
                result["audit_unavailable"] = "公开开发集没有该规则版本的审核样例。"
        except Exception as exc:
            LOGGER.info("Batch %s, attempt %s, %s: %s", batch_id, attempt_id, phase, exc)
            error = f"{phase}_failed"
            result["error"] = str(exc)[:500] or type(exc).__name__

        reference = None
        try:
            write_json(result_path, result)
            reference = result_path.relative_to(self.root).as_posix()
        except (OSError, ValueError, UnicodeError):
            LOGGER.exception("Could not persist attempt %s", attempt_id)
            error = error or "result_file_failed"

        with open_database(self.db) as connection, write_transaction(connection):
            store = ProductStore(connection)
            if store.finish_attempt(attempt_id, token, result_ref=reference, error_code=error,
                                    result_json=json.dumps(result, ensure_ascii=True, allow_nan=False)):
                if artifact is not None and batch["kind"] == "build":
                    store.register_artifact(artifact["artifact_id"], artifact["artifact_version"],
                                            artifact["directory"], artifact["sha256"])

    def _validate_rule(self, member, rule):
        key = rule_key(member)
        text = rule.get("rule_text")
        if not self.contracts.nonempty(text):
            raise ValueError(f"{key} · rule_text 必须为非空字符串")
        with open_database(self.db) as connection:
            registered = ProductStore(connection).get_rule(member["rule_id"], member["rule_version"])
        if registered is None or registered["content_sha256"] != sha256(text.encode("utf-8")).hexdigest():
            raise ValueError(f"{key} 原文与你已导入的版本不一致，请核对版本或更正记录")

    def _build(self, batch, attempt_id, token, run, rule):
        rules_path = run / "rules.jsonl"
        write_rows(rules_path, [rule])
        config = local_path(self.root, batch["input_path"]).with_name("config.json")
        artifact_id = f"build-{attempt_id}-{token}"
        directory = self.root / "artifacts" / artifact_id
        build = BuildWorkflow(self.contracts, self.path_digest, make_tools).run(
            rules_path, config, directory, model=audit_model() if batch["execution_mode"] == "live" else None,
        )
        read_artifact(directory, self.contracts, self.path_digest)
        return build | {"artifact_id": artifact_id, "sha256": self.path_digest(directory),
                        "directory": directory.relative_to(self.root).as_posix()}

    def _replay(self, task):
        path = DEMO_DIR / "predictions.jsonl"
        uid = task["audit_unit_id"]
        matches = [row for row in self.contracts.read_rows(path, False) if row["audit_unit_id"] == uid]
        if len(matches) != 1 or self.contracts.prediction_errors(matches[0], task):
            return {"audit_unavailable": "暂无通过公开协议校验的历史审核记录。"}
        usage = [row for row in self.contracts.read_rows(DEMO_DIR / "usage.jsonl", False)
                 if row["audit_unit_id"] == uid]
        tokens = [row["total_tokens"] for row in usage]
        manifest = self.contracts.strict_loads((HISTORICAL_ARTIFACT / "artifact_manifest.json").read_text("utf-8"))
        version = matches[0]["artifact_version"]
        digest = self.path_digest(HISTORICAL_ARTIFACT) if {row["artifact_version"] for row in manifest["entries"]} == {
            version
        } else None
        return {"audit": matches[0], "usage": {"calls": len(usage), "tokens": sum(tokens) if all(
                    value is not None for value in tokens) else None},
                "audit_artifact_sha256": digest, "demo_source": path.relative_to(WORKSPACE).as_posix()}

    def _audit(self, batch, task, artifact, run):
        folder = local_path(self.root, batch["input_path"]).parent
        directory = local_path(self.root, artifact["directory"])
        if self.path_digest(directory) != artifact["sha256"]:
            raise ValueError("已绑定审核产物哈希不一致")
        for material in task["materials"]:
            source = local_path(folder, material["relative_path"])
            path = local_path(run, material["relative_path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.contracts.regular_bytes(source))
        task_path = run / "audit_input.jsonl"
        write_rows(task_path, [task])
        result = self.runs._live_audit(task_path, directory, run)
        errors = self.contracts.prediction_errors(result["audit"], task, artifact["artifact_version"])
        if errors:
            raise ValueError(", ".join(errors))
        return result | {"audit_artifact_sha256": artifact["sha256"]}


def total_model_usage(usage_rows):
    records = [row for row in usage_rows if row and row["calls"]]
    return {"calls": sum(row["calls"] for row in records), **{
        field: sum(row[field] for row in records) if all(row.get(field) is not None for row in records) else None
        for field in ("tokens", "latency_ms")
    }}


def batch_metrics(rows, mode):
    counts = Counter(row["status"] for row in rows)
    audits = [row["result"]["audit"] for row in rows if "audit" in row["result"]]
    usage = [row["result"]["usage"] for row in rows if "usage" in row["result"]]
    return {
        "total": len(rows), **{status: counts[status] for status in ("queued", "running", "succeeded", "failed")},
        "audit_records": len(audits), "recovered_claims": sum(row["recovery_count"] for row in rows),
        "model_calls": sum(row["calls"] for row in usage) if mode == "live" and usage else (0 if mode == "demo" else None),
        "historical_calls": sum(row["calls"] for row in usage) if mode == "demo" and usage else None,
        "tokens": sum(row["tokens"] for row in usage) if usage and all(row["tokens"] is not None for row in usage) else None,
        "latency_ms": sum(row["latency_ms"] for row in audits) if audits else None,
        "cost_units": sum(row["cost_units"] for row in audits)
        if audits and all(row["cost_units"] is not None for row in audits) else None,
    }
