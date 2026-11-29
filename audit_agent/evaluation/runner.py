"""在独立子进程中运行已登记的插件，并归一化运行失败。"""

import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from ..plugins.base import SCHEMA_VERSION


def _failure(plugin, code, detail=None):
    record = {"code": code}
    if detail:
        record["detail"] = detail
    return plugin.report(errors=[record])


def _valid_report(report, plugin):
    return (
        isinstance(report, dict)
        and report.get("plugin_id") == plugin.plugin_id
        and report.get("plugin_version") == plugin.version
        and report.get("input_schema_version") == SCHEMA_VERSION
        and isinstance(report.get("metrics"), dict)
        and isinstance(report.get("diagnostics"), list)
        and isinstance(report.get("errors"), list)
    )


def run_plugin(plugin, inputs, outputs, references, *, protocol_dir, timeout=30):
    if not plugin.enabled:
        return _failure(plugin, "plugin_disabled")
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("插件时限应为有限正数")
    project = Path(__file__).resolve().parents[2]
    payload = {"entry": plugin.entry, "inputs": inputs, "outputs": outputs, "references": references,
               "context": {"schema_version": SCHEMA_VERSION, "purpose": "public_self_evaluation",
                           "plugin_id": plugin.plugin_id, "plugin_version": plugin.version,
                           "protocol_dir": str(Path(protocol_dir).resolve())}}
    # 仅传入 Python 定位项目所需的环境。推理凭据和输入文件路径不随插件调用传递。
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL") if key in os.environ}
    env.update(PYTHONPATH=str(project), PYTHONIOENCODING="utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="audit-plugin-") as directory:
            completed = subprocess.run(
                [sys.executable, "-B", "-m", "audit_agent.evaluation.worker"],
                input=json.dumps(payload, ensure_ascii=False, allow_nan=False),
                capture_output=True, text=True, encoding="utf-8", cwd=directory, env=env, timeout=timeout,
            )
        if completed.returncode:
            return _failure(plugin, "plugin_failed", completed.stderr[-1000:].strip())
        response = json.loads(completed.stdout)
        if isinstance(response, dict) and isinstance(response.get("failure"), dict):
            failure = response["failure"]
            return _failure(plugin, failure.get("code", "plugin_failed"), failure.get("detail"))
        report = response.get("report") if isinstance(response, dict) else None
        if not _valid_report(report, plugin):
            return _failure(plugin, "plugin_invalid_output")
        # 检查全部字段均能使用严格 JSON 序列化。
        json.dumps(report, allow_nan=False)
        return report
    except subprocess.TimeoutExpired:
        return _failure(plugin, "plugin_timeout")
    except (TypeError, ValueError):
        return _failure(plugin, "plugin_invalid_output")
    except OSError as error:
        return _failure(plugin, "plugin_failed", str(error))
