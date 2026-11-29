"""F07 参数与数值关系。R041 换算正背面重量和比较容差。"""

import re
from decimal import Decimal
from fractions import Fraction

from ..capabilities import within_relative_difference
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_text
from .rule_definition import Field, Rule, rule_check


_WEIGHT_FACTORS = {"kg": 1000, "千克": 1000, "公斤": 1000, "g": 1, "克": 1, "mg": Fraction(1, 1000), "毫克": Fraction(1, 1000)}


def _grams(fact):
    match = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)) *(\S+)", normalize_text(fact.raw_value))
    if match is None:
        return None
    factor = _WEIGHT_FACTORS.get(match.group(2))
    return Fraction(Decimal(match.group(1))) * factor if factor is not None else None


def _uses_face(task, fact, expected):
    context = task["metadata"].get("material_context")
    if not isinstance(context, dict):
        return True
    faces = [context.get(source.material_id, {}) for source in fact.sources]
    return any(not isinstance(face, dict) or face.get("face_id") in (None, expected) for face in faces)


def decide_r041(task, facts):
    """核对正背面来源，换算为克并比较 1% 闭区间。"""
    weights = []
    limited = []
    for face, name in (("front", "正面"), ("back", "背面")):
        fact = facts[f"{face}_weight"]
        if not fact.observed or not _uses_face(task, fact, face):
            limited.append(fact)
            if fact.status == "absent" and _uses_face(task, fact, face):
                return rule_check(FAIL, f"完整视图确认{name}缺少标称重量", fact)
            continue
        value = _grams(fact)
        if value is None:
            limited.append(fact)
        elif value <= 0:
            return rule_check(FAIL, f"{name}标称重量必须大于零", fact)
        else:
            weights.append((value, fact))
    if limited:
        return rule_check(UNKNOWN, "正背面重量或单位无法完整确认", *limited)
    (front, front_fact), (back, back_fact) = weights
    if within_relative_difference(front, back, percent=1):
        return rule_check(PASS, "正背面标称重量差不超过较大值的 1%", front_fact, back_fact)
    return rule_check(FAIL, "正背面标称重量差超过较大值的 1%", front_fact, back_fact)


RULES = {
    "R041@3.0": Rule("98358641eb78714be2dac7543f6dd2a653f523f38bd4c1cd0bbeb853acfe97d3", decide_r041, {
        "front_weight": Field("123 g", "正面标称重量的数值和单位原文，结合材料 face_id 确认来源。"),
        "back_weight": Field("0.123 kg", "背面标称重量的数值和单位原文，独立读数；禁止从正面补值。", example_page=2),
    }),
}
