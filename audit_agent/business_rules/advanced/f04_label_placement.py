"""F04 标签位置与载体。R021 核对字段是否同标签。"""

import re

from ..capabilities import share_group
from ..checks import FAIL, PASS, UNKNOWN
from .rule_definition import Field, Rule, raw_value, rule_check


def decide_r021(task, facts):
    """根据两个字段的标签 ID 与边界检查状态判断是否同标签。"""
    models, numbers, scan = (facts[name] for name in ("model_labels", "number_labels", "label_scan_complete"))
    if raw_value(models) and raw_value(numbers) and share_group(models.raw_value, numbers.raw_value):
        return rule_check(PASS, "型号和材料编号属于同一张可辨边界的标签", models, numbers)
    if (models.status == "absent" or numbers.status == "absent"
        or (models.observed and numbers.observed and raw_value(scan) is True)):
        return rule_check(FAIL, "确认缺少所需字段或两个字段分属不同标签", models, numbers, scan)
    return rule_check(UNKNOWN, "标签边界或字段归属无法确认", models, numbers, scan)


def _label_ids(value):
    return bool(value) and all(isinstance(item, str) and re.fullmatch(r"L[1-9][0-9]*", item) for item in value)


RULES = {
    "R021@3.0": Rule("5a44cbd4ca2ca81ceca3e1a6130d7324d597b1e8cc0a36adae3e8c84ebe565ca", decide_r021, {
        "model_labels": Field(["L1"], "先按真实边框给独立标签编号 L1、L2、L3。列出包含“型号”字段的标签编号，禁止返回字段文本或型号原值。边界不清用 unknown。", _label_ids),
        "number_labels": Field(["L1"], "列出包含“材料编号”字段的标签编号 L1、L2 等，须与 model_labels 共用同一套边框编号。两字段在同一个独立边框内才给相同编号。禁止输出材料编号原值。", _label_ids),
        "label_scan_complete": Field(True, "全部相关标签边界及需要检查的字段范围可确认才填 true。"),
    }),
}
