"""F06 警示与说明内容。R035 按申报语言核对规定文案。"""

import re

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_text
from .rule_definition import Field, Rule, nonempty_strings, raw_value, rule_check


def decide_r035(task, facts):
    """按申报语言匹配官方文案，并用检查范围区分缺句和未知。"""
    wording, scan = facts["wording"], facts["wording_scan_complete"]
    required = {"中文": ("保持干燥",), "英文": ("Keep dry",), "双语": ("保持干燥", "Keep dry")}
    language = task["metadata"].get("language_mode")
    if not isinstance(language, str) or normalize_text(language) not in required:
        return rule_check(UNKNOWN, "任务没有明确的中、英或双语申报", wording, scan)
    text = "\n".join(normalize_text(line) for line in (raw_value(wording) or ()))
    found = {"保持干燥": "保持干燥" in text, "Keep dry": bool(re.search(r"(?<!\w)Keep dry(?!\w)", text))}
    missing = [phrase for phrase in required[normalize_text(language)] if not found[phrase]]
    if not missing:
        return rule_check(PASS, "可见文字符合申报语言的精确文案", wording)
    message = "、".join(missing)
    if raw_value(scan) is True and (wording.observed or wording.status == "absent"):
        return rule_check(FAIL, f"完整可见的文案缺少 {message}", wording, scan)
    return rule_check(UNKNOWN, f"检查范围不足以确认是否有 {message}", wording, scan)


RULES = {
    "R035@3.0": Rule("9fe865549a5b9fea1f6371873829aa9f7990e9389de7019dcfb56fee7cc6d692", decide_r035, {
        "wording": Field(["示例中文文案", "Example English wording"], "逐行抄写可能涉及干燥的中英文文案，保留大小写和空格。", nonempty_strings),
        "wording_scan_complete": Field(True, "所有可能印有此类文案的区域都完整可辨才填 true。"),
    }),
}
