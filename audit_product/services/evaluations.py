"""Persist plugin settings and report which registered plugins were dispatched."""

import fcntl
from uuid import uuid4

from audit_agent.config import protocol_directory
from audit_agent.evaluation.runner import run_plugin
from audit_agent.plugins.registry import load_plugins

from audit_product.services.batches import PUBLIC_GOLD
from audit_product.services.runs import DEMO_DIR, SAMPLE_INPUT
from audit_product.services.snapshots import atomic_json, local_path


BUILTIN_PLUGINS = ("quality", "evidence")


class EvaluationService:
    def __init__(self, batches):
        self.root, self.contracts = batches.root, batches.contracts
        self.path = self.root / "evaluations" / "settings.json"

    def _settings(self):
        if not self.path.exists():
            return {}
        return self.contracts.strict_loads(self.path.read_text("utf-8"))["plugins"]

    def plugins(self):
        settings = self._settings()
        registry = load_plugins({"plugins": settings})
        return [registry[name] for name in dict.fromkeys((*BUILTIN_PLUGINS, *settings))]

    def configure(self, enabled):
        self.path.parent.mkdir(exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            settings = self._settings()
            registry = load_plugins({"plugins": settings})
            for name, value in enabled.items():
                if name not in registry or type(value) is not bool:
                    raise ValueError(f"评估插件设置无效 · {name}")
                settings[name] = settings.get(name, {}) | {"enabled": value}
            atomic_json(self.path, {"plugins": settings})

    def run(self, plugin_ids=None):
        plugins = self.plugins()
        requested = {plugin.plugin_id for plugin in plugins} if plugin_ids is None else set(plugin_ids)
        if not requested or requested - {plugin.plugin_id for plugin in plugins}:
            raise ValueError("请选择已登记的评估插件")
        inputs, outputs, references = (
            self.contracts.read_rows(path, False)
            for path in (SAMPLE_INPUT, DEMO_DIR / "predictions.jsonl", PUBLIC_GOLD)
        )
        results = []
        for plugin in plugins:
            if plugin.plugin_id not in requested:
                continue
            if not plugin.enabled:
                results.append({"plugin_id": plugin.plugin_id, "calls": 0, "status": "disabled",
                                "report": None})
                continue
            report = run_plugin(plugin, inputs, outputs, references, protocol_dir=protocol_directory())
            results.append({"plugin_id": plugin.plugin_id, "calls": 1,
                            "status": "failed" if report["errors"] else "succeeded", "report": report})
        run_id = f"eval-{uuid4().hex}"
        record = {"eval_id": run_id, "source": "公开开发集历史审核", "plugins": results}
        atomic_json(self.root / "evaluations" / run_id / "report.json", record)
        return record

    def reports(self):
        directory = self.root / "evaluations"
        return sorted((path.parent.name for path in directory.glob("eval-*/report.json")),
                      key=lambda run_id: (directory / run_id / "report.json").stat().st_mtime_ns, reverse=True)

    def report(self, run_id):
        path = local_path(self.root, f"evaluations/{run_id}/report.json")
        return self.contracts.strict_loads(path.read_text("utf-8"))
