"""Read frozen material references and export one consistent batch snapshot."""

import csv
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from audit_agent.config import protocol_directory
from audit_agent.contracts.official_protocol import write_json, write_rows
from audit_agent.evaluation.runner import run_plugin

from audit_product.services.batches import HISTORICAL_ARTIFACT, PUBLIC_GOLD, PUBLIC_REFERENCE, batch_metrics
from audit_product.services.evaluations import EvaluationService
from audit_product.services.runs import SAMPLE_INPUT
from audit_product.services.snapshots import local_path
from audit_product.storage import ProductStore, open_database


class ReviewService:
    def __init__(self, batches):
        self.batches = batches
        self.db, self.root = batches.db, batches.root
        self.contracts, self.path_digest = batches.contracts, batches.path_digest

    def task(self, batch, unit_key):
        path = local_path(self.root, batch["input_path"])
        if batch["execution_mode"] is not None:
            member = self.batches.read_members(batch)[unit_key]
            return member["task"], path.parent
        path = path.with_name("audit_input.jsonl")
        tasks = self.contracts.read_rows(path, False)
        return next((task for task in tasks if task["audit_unit_id"] == unit_key), None), path.parent

    def public_tasks(self):
        return {task["audit_unit_id"]: task for task in self.contracts.read_rows(SAMPLE_INPUT, False)}

    def reference(self, uid):
        task = self.public_tasks().get(uid)
        rows = [row for row in self.contracts.read_rows(PUBLIC_REFERENCE, False) if row["audit_unit_id"] == uid]
        if task is None or len(rows) != 1 or self.contracts.prediction_errors(rows[0], task):
            raise ValueError("找不到合法的公开参考证据")
        return task, SAMPLE_INPUT.parent, rows[0]

    def materials(self, task, evidence):
        pages = {(item["material_id"], item["page_index"]): item for item in task["materials"]}
        grouped = {key: [] for key in pages}
        unmatched = []
        for item in evidence:
            key = (item["material_id"], item["page_index"])
            if key in grouped:
                grouped[key].append(item)
            else:
                unmatched.append(key)
        return pages, grouped, unmatched

    def image(self, root, material):
        if material["media_type"] not in ("image/png", "image/jpeg"):
            raise ValueError("工作台支持 PNG 和 JPEG 源页，请在本机打开原文件核对该页")
        relative = material["relative_path"]
        if not self.contracts.safe_relative(relative):
            raise ValueError("材料路径无效")
        return self.contracts.regular_bytes(local_path(root, relative))

    def audit_sha256(self, result):
        if "audit_artifact_sha256" in result:
            return result["audit_artifact_sha256"]
        audit = result.get("audit")
        if audit is None:
            return None
        if result.get("build", {}).get("artifact_version") == audit["artifact_version"]:
            return result["build"]["sha256"]
        if result.get("demo_source"):
            try:
                manifest = self.contracts.strict_loads((HISTORICAL_ARTIFACT / "artifact_manifest.json").read_text("utf-8"))
                if {row["artifact_version"] for row in manifest["entries"]} == {audit["artifact_version"]}:
                    return self.path_digest(HISTORICAL_ARTIFACT)
            except (OSError, ValueError, KeyError):
                pass
        return None

    def export(self, batch_id):
        batch = self.batches.batch(batch_id)
        if batch["execution_mode"] is None:
            raise ValueError("请选择构建中心或版本中心提交的批次")
        snapshot = self.batches.snapshot(batch_id)
        members = self.batches.read_members(batch, verify=True)
        metrics = batch_metrics(snapshot, batch["execution_mode"])
        units, predictions, tasks = [], [], []
        for row in snapshot:
            task = members[row["unit_key"]]["task"]
            if task is not None:
                tasks.append(task)
            unit, audit = self._export_row(batch, row, task)
            units.append(unit)
            if audit is not None:
                predictions.append(audit)
        metrics.update({"prediction_rows": len(predictions), "audit_units": len(tasks),
                        "quality_evaluation": self._evaluate_quality(tasks, predictions)})
        export_id = f"export-{uuid4().hex}"
        exports = self.root / "exports"
        exports.mkdir(exist_ok=True)
        destination = exports / export_id
        with TemporaryDirectory(prefix=".export-", dir=exports) as temporary:
            staged = Path(temporary) / "snapshot"
            staged.mkdir()
            write_rows(staged / "predictions.jsonl", predictions)
            write_json(staged / "metrics.json", metrics)
            with (staged / "units.csv").open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(units[0]))
                writer.writeheader()
                writer.writerows(units)
            manifest = {"export_id": export_id, "batch_id": batch_id, "kind": batch["kind"],
                        "mode": batch["execution_mode"], "input_sha256": batch["input_sha256"],
                        "artifact_id": batch["artifact_id"], "artifact_version": batch["artifact_version"],
                        "artifact_sha256": batch["artifact_sha256"], "units": units, "metrics": metrics,
                        "file_sha256": {path.name: self.path_digest(path) for path in staged.iterdir()}}
            write_json(staged / "manifest.json", manifest)
            digest = self.path_digest(staged / "manifest.json")
            staged.rename(destination)
        self._record_export(export_id, batch_id, destination, digest)
        return manifest

    def _record_export(self, export_id, batch_id, directory, digest):
        with open_database(self.db) as connection:
            ProductStore(connection).record_export(export_id, batch_id, directory.relative_to(self.root).as_posix(),
                                                   digest)

    def exports(self, batch_id):
        with open_database(self.db) as connection:
            return [dict(row) for row in ProductStore(connection).list_exports(batch_id)]

    def _export_manifest(self, export_id):
        with open_database(self.db) as connection:
            record = ProductStore(connection).get_export(export_id)
        if record is None:
            raise ValueError(f"导出 {export_id} 未登记，请从审核工作台重新生成")
        directory = local_path(self.root, record["directory"])
        raw = self.contracts.regular_bytes(local_path(directory, "manifest.json"))
        if sha256(raw).hexdigest() != record["manifest_sha256"]:
            raise ValueError(f"导出 {export_id} 的清单哈希不一致，请重新生成")
        return directory, raw, self.contracts.strict_loads(raw.decode("utf-8"))

    def exported(self, export_id):
        return self._export_manifest(export_id)[2]

    def download(self, export_id, filename):
        if filename not in ("manifest.json", "metrics.json", "units.csv", "predictions.jsonl"):
            raise ValueError(f"未知导出文件 {filename}")
        directory, manifest_bytes, manifest = self._export_manifest(export_id)
        if filename == "manifest.json":
            return manifest_bytes
        raw = self.contracts.regular_bytes(local_path(directory, filename))
        if sha256(raw).hexdigest() != manifest["file_sha256"][filename]:
            raise ValueError(f"{filename} 哈希不一致，请重新生成批次导出")
        return raw

    def _export_row(self, batch, row, task):
        result = row["result"]
        built = result.get("build", {})
        audit = result.get("audit")
        reason = result.get("audit_unavailable") or row["error_code"] or row["status"]
        expected = None if batch["execution_mode"] == "demo" else (
            batch["artifact_version"] or built.get("artifact_version")
        )
        if audit is not None:
            errors = self.contracts.prediction_errors(audit, task, expected) if task is not None else ["no_input"]
            if errors:
                audit = None
                reason = ", ".join(errors)
        unit = {key: row[key] for key in ("batch_id", "position", "unit_key", "rule_id", "rule_version",
                                         "attempt_id", "attempt_no", "retry_of", "status", "error_code",
                                         "recovery_count", "recovered_at")}
        usage = result.get("usage", {})
        return unit | {
            "audit_unit_id": task["audit_unit_id"] if task else None,
            "mode": batch["execution_mode"], "artifact_id": batch["artifact_id"] or built.get("artifact_id"),
            "artifact_version": batch["artifact_version"] or built.get("artifact_version"),
            "artifact_sha256": batch["artifact_sha256"] or built.get("sha256"),
            "audit_artifact_version": audit["artifact_version"] if audit else None,
            "audit_artifact_sha256": result.get("audit_artifact_sha256") if audit else None,
            "prediction_omission": None if audit else reason,
            "execution_status": audit["execution_status"] if audit else None,
            "label": audit["label"] if audit else None, "applicability": audit["applicability"] if audit else None,
            "latency_ms": audit["latency_ms"] if audit else None, "cost_units": audit["cost_units"] if audit else None,
            "model_calls": usage.get("calls") if batch["execution_mode"] == "live" else 0,
            "historical_calls": usage.get("calls") if batch["execution_mode"] == "demo" else None,
            "tokens": usage.get("tokens"),
        }, audit

    def _evaluate_quality(self, tasks, predictions):
        if not tasks:
            return None
        ids = {task["audit_unit_id"] for task in tasks}
        refs = [row for row in self.contracts.read_rows(PUBLIC_GOLD, False) if row["audit_unit_id"] in ids]
        if len(refs) != len(tasks):
            return None
        # Export quality is computed over the frozen public cohort, including missing predictions.
        plugin = next(plugin for plugin in EvaluationService(self.batches).plugins() if plugin.plugin_id == "quality")
        if not plugin.enabled:
            return None
        report = run_plugin(plugin, tasks, predictions, refs, protocol_dir=protocol_directory())
        return report["metrics"] if not report["errors"] else None
