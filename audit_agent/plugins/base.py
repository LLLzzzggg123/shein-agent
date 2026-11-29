"""评估插件的 JSON 调用约定，与外部 Tool 的接口分离。"""

from dataclasses import dataclass
from typing import Protocol


SCHEMA_VERSION = "1.3.1"


class EvaluationPlugin(Protocol):
    def __call__(self, inputs: list, outputs: list, references: list, context: dict) -> dict:
        ...


@dataclass(frozen=True)
class PluginSpec:
    plugin_id: str
    entry: str
    version: str = "1.0"
    enabled: bool = True

    def report(self, metrics=None, diagnostics=(), errors=()):
        return {"plugin_id": self.plugin_id, "plugin_version": self.version,
                "input_schema_version": SCHEMA_VERSION, "metrics": {} if metrics is None else metrics,
                "diagnostics": list(diagnostics), "errors": list(errors)}
