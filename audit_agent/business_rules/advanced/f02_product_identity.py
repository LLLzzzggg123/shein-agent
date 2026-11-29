"""F02 商品身份与型号。R010 区分主型号和兼容型号。"""

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model
from .rule_definition import Field, Rule, nonempty_strings, rule_check


def decide_r010(task, facts):
    """按主型号字段比较申报，保留主型号无法确认的状态。"""
    main, compatible = facts["main_model"], facts["compatible_models"]
    declared = task["metadata"].get("declared_model")
    if compatible.status == "absent" and main.observed:
        return rule_check(PASS, "完整范围只列出主型号，未同时列出兼容型号", main, compatible)
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少明确的申报型号", main)
    declared = normalize_model(declared)
    if main.observed:
        if normalize_model(main.raw_value) == declared:
            return rule_check(PASS, "申报型号与包装主型号一致", main)
        if not compatible.observed:
            return rule_check(UNKNOWN, "主型号与申报不同，无法确认是否同时列有兼容型号", main, compatible)
        return rule_check(FAIL, "主型号与申报不一致，兼容型号不可替代", main, compatible)
    if main.status == "absent" and compatible.observed:
        if any(normalize_model(item) == declared for item in compatible.raw_value):
            return rule_check(FAIL, "申报型号只在兼容列表中，明确无对应主型号", main, compatible)
    return rule_check(UNKNOWN, "包装主型号无法确认", main, compatible)


RULES = {
    "R010@3.0": Rule("5a2681927139b3c25d1ad78d7f43499fc9ded03da4992079969ce17d3e52708e", decide_r010, {
        "main_model": Field("示例主型号", "只读明确标作“主型号”的原文。遮挡时不可复制兼容型号，保留 occluded/unreadable。"),
        "compatible_models": Field(["示例兼容型号"], "逐项抄录明确位于兼容型号字段的型号。", nonempty_strings),
    }),
}
