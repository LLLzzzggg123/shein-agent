"""F03 字段完整性与格式。R014 校验批次格式与公历日期。"""

import re

from ..capabilities import field_availability
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_text, parse_date
from .rule_definition import Field, Rule, rule_check


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def decide_r014(task, facts):
    """验证批次号的原始连字符、位数和公历日期。"""
    batch = facts["batch_number"]
    if not batch.observed:
        return _unavailable(batch, "包装批次号")
    raw = batch.raw_value
    match = re.fullmatch(r"([0-9]{4})([0-9]{2})([0-9]{2})-[0-9]{3}", normalize_text(raw))
    if raw.count("-") != 1 or match is None:
        return rule_check(FAIL, "批次号须为八位日期、半角连字符和恰好三位流水号", batch)
    if parse_date("-".join(match.groups())) is None:
        return rule_check(FAIL, "批次号中的日期不是实际公历日期", batch)
    return rule_check(PASS, "批次号结构和公历日期均合法", batch)


RULES = {
    "R014@3.0": Rule("7ec380b6471a3a7cf80092b34f44f94c1bb2c6fef86753e03f71436043d9307c", decide_r014, {
        "batch_number": Field("示例批次号", "包装中明确标作“批次号”的完整原值。保留连字符全半角、位数和前导零。"),
    }),
}
