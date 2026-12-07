"""Keep a restart counter and compare selected durable IDs with a saved checkpoint."""

import fcntl
import json
from datetime import datetime, timezone

from audit_product.services.snapshots import atomic_json
from audit_product.storage import ProductStore, open_database


class PersistenceService:
    def __init__(self, db):
        self.db = db
        self.path = db.parent / "persistence.json"

    def _read(self):
        return json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}

    def _update(self, change):
        with self.path.with_suffix(".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            state = self._read()
            change(state)
            atomic_json(self.path, state)
        return state

    def start(self):
        def update(state):
            state["startup_count"] = state.get("startup_count", 0) + 1
            state["previous_start"] = state.get("started_at")
            state["started_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

        return self._update(update)

    def schema(self):
        with open_database(self.db) as connection:
            return ProductStore(connection).schema_version()

    def entities(self, batch_id=None):
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            rules = store.list_rules()
            batches = store.execution_batches() or store.list_workbench_runs()
            selected = batch_id or (batches[0]["batch_id"] if batches else None)
            attempts = store.batch_snapshot(selected) if selected else []
            result = next((row for row in attempts if row["status"] == "succeeded" and row["result_ref"]), None)
            if result is None:
                result = next((row for row in attempts if row["result_ref"]), None)
            batch = store.get_batch(selected) if selected else None
            artifact = store.get_pointer("active")
            if artifact is None and result and result["result_json"]:
                built = json.loads(result["result_json"]).get("build")
                artifact = store.get_artifact(built["artifact_id"]) if built else None
            rule = store.get_rule(result["rule_id"], result["rule_version"]) if result else (rules[0] if rules else None)
            return {
                "规则": f"{rule['rule_id']}@{rule['rule_version']}" if rule else None,
                "任务": selected, "结果": result["result_ref"] if result else None,
                "尝试": result["attempt_id"] if result else None,
                "版本": artifact["artifact_id"] if artifact else (batch["artifact_id"] if batch else None),
            }

    def save_checkpoint(self):
        entities = self.entities()

        def update(state):
            state["checkpoint"] = {"startup_count": state["startup_count"], "entities": entities}

        return self._update(update)["checkpoint"]

    def status(self):
        state = self._read()
        checkpoint = state.get("checkpoint")
        if not checkpoint:
            return state, []
        expected = checkpoint["entities"]
        with open_database(self.db) as connection:
            store = ProductStore(connection)
            rule_key = expected["规则"]
            attempt = store.get_attempt(expected["尝试"]) if expected["尝试"] is not None else None
            found = {
                "规则": store.get_rule(*rule_key.split("@", 1)) if rule_key else None,
                "任务": store.get_batch(expected["任务"]) if expected["任务"] else None,
                "结果": attempt and attempt["result_ref"] == expected["结果"]
                and (self.db.parent / expected["结果"]).is_file(),
                "版本": store.get_artifact(expected["版本"]) if expected["版本"] else None,
            }
        return state, [{"对象": label, "检查点 ID": expected[label], "状态": (
            "一致" if found[label] else "待创建" if expected[label] is None else "未找到"
        )} for label in ("规则", "任务", "结果", "版本")]
