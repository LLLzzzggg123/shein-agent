"""独立评估工作流。读取指定参考与预测，调用插件，写出报告。"""

import os
import tempfile
from pathlib import Path

from ..contracts.official_protocol import write_json
from ..evaluation.runner import run_plugin


class EvaluateWorkflow:
    def __init__(self, contracts, protocol_dir, plugins):
        self.contracts = contracts
        self.protocol_dir = protocol_dir
        self.plugins = plugins

    def run(self, plugin_id, inputs, outputs, references, out, *, timeout=30):
        if plugin_id not in self.plugins:
            raise ValueError(f"评估插件未注册 {plugin_id}")
        if out.exists() or out.is_symlink():
            raise ValueError(f"评估报告已存在 {out}")
        payload = [self.contracts.read_rows(path, False) for path in (inputs, outputs, references)]
        report = run_plugin(self.plugins[plugin_id], *payload, protocol_dir=self.protocol_dir, timeout=timeout)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".audit-evaluation-", dir=out.parent) as temporary:
            staged = Path(temporary) / "report.json"
            write_json(staged, report)
            os.link(staged, out)
        return report
