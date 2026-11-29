"""校验规则解读计划，并按规则、模型与提示词复用计划。

计划包含候选路线、取证要求、关键词和需要回看原图的条件。
缓存键绑定规则编号、版本、原文、总则、补充口径、模型、提示词与结构版本。
RuleMemory 使用每个缓存键的文件锁及临时文件，支持多进程共享缓存。
直接审核分支按需读取缓存。构建时预先解读的计划保存在冻结产物里。
缓存失效范围在本文件定义。解读提示在 agents.prompts，计划格式校验在 business_rules.rule_plan。
"""

import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path

from ..agents.prompts import RULE_ANALYSIS_PROMPT
from ..business_rules.rule_plan import validate_plan


class RuleMemory:
    """保存规则分析。同一进程或多个进程同时遇到同一规则时共用缓存。"""

    def __init__(self, directory):
        self.directory = Path(directory)

    def get_or_analyze(self, *, rule_id, version, rule_text, general, supplement, model, analyze,
                       rule_prompt=RULE_ANALYSIS_PROMPT):
        rule = {
            "rule_id": rule_id,
            "version": version,
            "rule_text": rule_text,
            "general": general,
            "supplement": supplement,
        }
        content = {"rule": rule, "model": model, "prompt": rule_prompt, "schema_version": 1}
        serialized = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        key = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        cache = self.directory / f"{key}.json"

        # 锁只覆盖当前规则的缓存键，其他规则可以并行分析。
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / f"{key}.lock").open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            plan = self._read_plan(cache, key)
            if plan is not None:
                return plan, True

            plan = validate_plan(analyze(rule))
            record = {"key": key, "rule_id": rule_id, "version": version, "model": model, "plan": plan}
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    json.dump(record, stream, ensure_ascii=False, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.replace(temporary, cache)
                finally:
                    temporary.unlink(missing_ok=True)
            return plan, False

    @staticmethod
    def _read_plan(cache, key):
        try:
            item = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(item, dict) and item.get("key") == key:
                return validate_plan(item.get("plan"))
        except (FileNotFoundError, UnicodeDecodeError, ValueError):
            pass
        return None
