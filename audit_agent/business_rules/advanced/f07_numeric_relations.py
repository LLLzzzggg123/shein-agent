"""F07 参数与数值关系。R037–R042 换算容量、重量、高度和日期区间。"""

import re
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

from ..capabilities import field_availability, within_relative_difference
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_text, parse_date
from .rule_definition import Field, Rule, rule_check


_WEIGHT_FACTORS = {"kg": 1000, "千克": 1000, "公斤": 1000, "g": 1, "克": 1, "mg": Fraction(1, 1000), "毫克": Fraction(1, 1000)}


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def _grams(fact):
    match = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)) *(\S+)", normalize_text(fact.raw_value))
    if match is None:
        return None
    factor = _WEIGHT_FACTORS.get(match.group(2))
    return Fraction(Decimal(match.group(1))) * factor if factor is not None else None


def _grams_g_kg(fact):
    """R038 只允许原文规定的 g 与 kg。"""
    match = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)) *(g|kg)",
                         normalize_text(fact.raw_value))
    if match is None:
        return None
    return Fraction(Decimal(match.group(1))) * (1000 if match.group(2) == "kg" else 1)


def _positive_number(value):
    return type(value) in (int, float) and not isinstance(value, bool) and value >= 0


def _milliliters(value):
    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(ml|l)", normalize_text(value), re.I)
    if match is None:
        return None
    number = Decimal(match.group(1))
    return number if match.group(2).lower() == "ml" else number * 1000


def _height_range_cm(value):
    match = re.fullmatch(
        r"([0-9]+(?:\.[0-9]+)?)\s*(cm|mm)?\s*(?:-|~|—|至)\s*([0-9]+(?:\.[0-9]+)?)\s*(cm|mm)?",
        normalize_text(value), re.I)
    if match is None:
        return None
    first_unit, second_unit = match.group(2), match.group(4)
    unit = (first_unit or second_unit or "").lower()
    if unit not in ("cm", "mm"):
        return None

    def to_cm(number, source):
        return Decimal(number) if source.lower() == "cm" else Decimal(number) / 10

    return (to_cm(match.group(1), (first_unit or unit).lower()),
            to_cm(match.group(3), (second_unit or unit).lower()))


def _applicability_r037(task):
    if not _positive_number(task["metadata"].get("declared_capacity_ml")):
        return "unknown", "缺少有效的 declared_capacity_ml"
    return "applicable", ""


def decide_r037(task, facts):
    """包装容量须与 declared_capacity_ml 精确一致。"""
    capacity = facts["capacity_text"]
    declared = task["metadata"].get("declared_capacity_ml")
    if not _positive_number(declared):
        return rule_check(UNKNOWN, "缺少有效的申报容量", capacity)
    if not capacity.observed:
        return _unavailable(capacity, "包装容量")
    value = _milliliters(capacity.raw_value)
    if value is None:
        return rule_check(FAIL, "包装容量单位或格式不符合 L/mL", capacity)
    if value == Decimal(str(declared)):
        return rule_check(PASS, "包装容量换算后与申报容量一致", capacity)
    return rule_check(FAIL, "包装容量换算后与申报容量不一致", capacity)


def decide_r038(task, facts):
    """净重和总重须为正数，净重不得大于总重。"""
    net, gross = facts["net_weight"], facts["gross_weight"]
    values = []
    for name, fact in (("净重", net), ("总重", gross)):
        if not fact.observed:
            if fact.status == "absent":
                return rule_check(FAIL, f"完整范围缺少{name}", fact)
            return rule_check(UNKNOWN, f"{name}无法确认", fact)
        value = _grams_g_kg(fact)
        if value is None or value <= 0:
            return rule_check(FAIL, f"{name}不是合法的正重量", fact)
        values.append((value, fact))
    (net_value, net_fact), (gross_value, gross_fact) = values
    if net_value > gross_value:
        return rule_check(FAIL, "净重大于总重", net_fact, gross_fact)
    return rule_check(PASS, "净重和总重为正数且净重不大于总重", net_fact, gross_fact)


def _applicability_r039(task):
    if not _positive_number(task["metadata"].get("declared_height_cm")):
        return "unknown", "缺少有效的 declared_height_cm"
    return "applicable", ""


def decide_r039(task, facts):
    """包装高度区间须包含 declared_height_cm，端点允许相等。"""
    height_range = facts["height_range"]
    declared = task["metadata"].get("declared_height_cm")
    if not _positive_number(declared):
        return rule_check(UNKNOWN, "缺少有效的申报高度", height_range)
    if not height_range.observed:
        return _unavailable(height_range, "包装高度区间")
    parsed = _height_range_cm(height_range.raw_value)
    if parsed is None:
        return rule_check(FAIL, "高度区间单位或格式不符合 cm/mm", height_range)
    low, high = parsed
    if low > high:
        return rule_check(FAIL, "高度区间下界大于上界", height_range)
    declared_value = Decimal(str(declared))
    if low <= declared_value <= high:
        return rule_check(PASS, "高度区间包含申报高度", height_range)
    return rule_check(FAIL, "高度区间不包含申报高度", height_range)


def _numbers(value):
    return (isinstance(value, list)
            and all(type(item) in (int, float) and not isinstance(item, bool) for item in value))


def decide_r040(task, facts):
    """三类填充物百分比须在 0–100 且合计恰好 100%。"""
    values, scan = facts["filler_percentages"], facts["filler_scan_complete"]
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "填充物百分比检查范围不完整", values, scan)
    if values.status == "absent":
        return rule_check(FAIL, "完整范围没有填充物百分比", values, scan)
    if not values.observed:
        return rule_check(UNKNOWN, "填充物百分比无法确认", values)
    if len(values.raw_value) != 3:
        return rule_check(FAIL, "填充物百分比不是三类完整值", values)
    if any(item < 0 or item > 100 for item in values.raw_value):
        return rule_check(FAIL, "填充物百分比超出 0–100", values)
    total = sum(Decimal(str(item)) for item in values.raw_value)
    if total == 100:
        return rule_check(PASS, "三类填充物百分比合计恰好 100%", values)
    return rule_check(FAIL, "三类填充物百分比合计不是 100%", values)


def _applicability_r042(task):
    scenario = task["metadata"].get("scenario")
    if not isinstance(scenario, dict) or "is_practice_box" not in scenario:
        return "unknown", "缺少 scenario.is_practice_box"
    value = scenario["is_practice_box"]
    if not isinstance(value, bool):
        return "unknown", "scenario.is_practice_box 不是布尔值"
    if not value:
        return "not_applicable", "商品未申报练习盒"
    return "applicable", ""


def decide_r042(task, facts):
    """审核基准日须位于生产日到生产日后 30 个自然日内。"""
    production_fact = facts["production_date"]
    production_raw = task["metadata"].get("production_date")
    production = parse_date(production_raw) if isinstance(production_raw, str) else None
    if production is None and production_fact.observed:
        production = parse_date(production_fact.raw_value)
    review = parse_date(task["review_date"])
    if production is None:
        if production_fact.status == "absent" or production_fact.observed:
            return rule_check(FAIL, "生产日明确缺失或不合法", production_fact)
        return rule_check(UNKNOWN, "生产日无法确认", production_fact)
    if review is None:
        return rule_check(UNKNOWN, "审核基准日无法确认", production_fact)
    if review < production:
        return rule_check(FAIL, "审核基准日早于生产日", production_fact)
    if review > production + timedelta(days=30):
        return rule_check(FAIL, "审核基准日晚于生产日后 30 个自然日", production_fact)
    return rule_check(PASS, "审核基准日位于生产日起 30 个自然日内", production_fact)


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
    "R037@3.0": Rule("19913fa1abe3248110ca8e042c745fae0f9b92357f415f7628bdb90b22e334ee", decide_r037, {
        "capacity_text": Field(
            "1 L",
            "只读包装上明确标作容量或净含量的数值和单位原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。",
            lambda value: isinstance(value, str) and bool(normalize_text(value))),
    }, _applicability_r037),
    "R038@3.0": Rule("f8c73691a7a3dc4ad6f79cea477167762a6d3dfd265828e7634a3b05fa17d0dc", decide_r038, {
        "net_weight": Field("750 g", "只读包装上明确标作净重的数值和单位原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
        "gross_weight": Field("0.8 kg", "只读包装上明确标作总重或毛重的数值和单位原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }),
    "R039@3.0": Rule("391a92bb09acf7304b31d40f5c3ee3f33010bff9eb88f297514dce3dfafa0580", decide_r039, {
        "height_range": Field(
            "50-70 cm",
            "只读包装上明确标作可调高度的区间原文，保留单位和上下界；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }, _applicability_r039),
    "R040@3.0": Rule("468a212da2094a027d22b3cfadc72afbf6a36ea2b2512ae3f9d2fd7dec8e43d8", decide_r040, {
        "filler_percentages": Field(
            [30, 30, 40],
            "按包装声明顺序抄录三类练习填充物的百分比数值，不带百分号；缺失的类别不要补 0。完整范围没有该表用 absent，遮挡或不完整用 unknown。",
            _numbers),
        "filler_scan_complete": Field(True, "三类填充物百分比和类别都完整可辨才填 true。"),
    }),
    "R041@3.0": Rule("98358641eb78714be2dac7543f6dd2a653f523f38bd4c1cd0bbeb853acfe97d3", decide_r041, {
        "front_weight": Field("123 g", "正面标称重量的数值和单位原文，结合材料 face_id 确认来源。"),
        "back_weight": Field("0.123 kg", "背面标称重量的数值和单位原文，独立读数；禁止从正面补值。", example_page=2),
    }),
    "R042@3.0": Rule("7cae492c0cb75ae31391bcab57d24fd6a0139617ce2b1bb8939078162399c66a", decide_r042, {
        "production_date": Field(
            "2030-01-01",
            "包装上明确写出的生产日原文；任务 metadata 已给出生产日时仍可核对材料。完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }, _applicability_r042),
}
