"""从规则原文生成证据要求，并在本地缓存。"""

import fcntl
import hashlib
import json
import os
import tempfile
from pathlib import Path


RULE_ANALYSIS_PROMPT = """将指定版本的规则原文、总则和补充说明转为可复用的取证清单。本次没有商品事实或图片，请保留原始边界与优先级，不补写常识阈值，不引用未给出的元数据字段。

先按适用条件、特别冲突或例外、实体要求列出会改变结论的证据。每项 evidence 写 fact（需要证实的谓词或条件）、source（来自哪类材料或申报）、kind（必须逐字填写 text、visual 或 metadata 之一）。把字段值与它所在的视觉位置拆开。涉及多个来源时明确各自的字段与配对依据。只保留输入所指定版本的阈值、边界与规则空缺。材料的正反面等来源可以由任务明确提供，核对这些来源中的文字值时，不需要据此增加视觉条件。

最后按证据选择 route，并按以下顺序检查：
1. 如果原文要求确认实际标签边界、物理载体或连接、指定画面里的形状、位置、颜色、遮挡或标记，写入 visual 证据并选 image。有适用性分支或尺寸例外仍按此处理，OCR 未读出某行也不能证实其缺失。
2. 如果规定的是多项之间的配对或归属关系，且材料可能通过明确文字记录或通过视觉版式表达该关系，选 conditional。fallback 写清 OCR 必须读到什么关系才能独立审核。两列文本、文字邻近或坐标对齐不等于存在配对。
3. 如果决定性证据只涉及明确命名的文本字段、数值、日期、文字清单或申报数据，选 ocr。分开读取不同来源的具体字段、按同一规定字段比对均可视为文字审核。普通的字迹可能读不清写入 fallback 即可。

只输出一个 JSON 对象，包含 evidence、keywords、fallback、route 四个必填字段。evidence 是非空数组，每项恰含 fact、source、kind 字符串。keywords 是关键字段、阈值、规则短语的字符串数组。fallback 是描述必须回看原图的条件的一句话。route 是 image、conditional、ocr 中的一个字符串。"""


def _nonempty(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def validate_plan(plan):
    """将模型输出收敛到缓存约定的字段，拒绝不完整或自相矛盾的计划。"""
    if not isinstance(plan, dict) or plan.get("route") not in ("image", "ocr", "conditional"):
        raise ValueError("无效的规则分流类型")
    keywords = plan.get("keywords")
    if not isinstance(keywords, list) or len(keywords) > 40 or not all(_nonempty(k, 120) for k in keywords):
        raise ValueError("无效的关键词列表")
    evidence = plan.get("evidence")
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 30:
        raise ValueError("缺少有效的证据要求")
    clean_evidence = []
    for item in evidence:
        if (
            not isinstance(item, dict)
            or not _nonempty(item.get("fact"), 500)
            or not _nonempty(item.get("source"), 250)
            or item.get("kind") not in ("text", "visual", "metadata")
        ):
            raise ValueError("证据要求结构无效")
        clean_evidence.append({key: item[key].strip() for key in ("fact", "source", "kind")})
    if plan["route"] == "ocr" and any(item["kind"] == "visual" for item in clean_evidence):
        raise ValueError("纯文字路径仍要求视觉证据")
    if not _nonempty(plan.get("fallback"), 500):
        raise ValueError("缺少回退条件")
    return {
        "route": plan["route"],
        "keywords": [k.strip() for k in keywords],
        "evidence": clean_evidence,
        "fallback": plan["fallback"].strip(),
    }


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
