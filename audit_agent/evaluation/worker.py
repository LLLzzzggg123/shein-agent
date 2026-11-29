"""评估子进程入口。向插件提供序列化快照，检查输入对象有无改写。"""

import importlib
import json
import sys
from contextlib import redirect_stdout


def _send(response):
    print(json.dumps(response, ensure_ascii=False, allow_nan=False))


def main():
    payload = json.load(sys.stdin)
    context = payload["context"]
    sys.path.insert(0, context["protocol_dir"])
    original = [payload[key] for key in ("inputs", "outputs", "references", "context")]
    snapshot = json.dumps(original, sort_keys=True, allow_nan=False)
    try:
        module, name = payload["entry"].split(":", 1)
        with redirect_stdout(sys.stderr):
            plugin = getattr(importlib.import_module(module), name)
            report = plugin(*original)
    except Exception as error:
        _send({"failure": {"code": "plugin_failed", "detail": f"{type(error).__name__}: {error}"[:1000]}})
        return
    try:
        if json.dumps(original, sort_keys=True, allow_nan=False) != snapshot:
            _send({"failure": {"code": "plugin_input_mutation"}})
            return
    except (TypeError, ValueError):
        _send({"failure": {"code": "plugin_input_mutation"}})
        return
    try:
        _send({"report": report})
    except (TypeError, ValueError):
        _send({"failure": {"code": "plugin_invalid_output"}})


if __name__ == "__main__":
    main()
