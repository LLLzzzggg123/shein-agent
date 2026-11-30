"""F03 字段完整性与格式。R013–R018 校验编号、数量、地址、日期和双语字段。"""

import re
from urllib.parse import urlsplit

from ..capabilities import field_availability
from ..checks import FAIL, NOT_APPLICABLE, PASS, UNKNOWN
from ..comparisons import normalize_text, parse_date
from .rule_definition import Field, Rule, rule_check


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def decide_r013(task, facts):
    """材料编号须为大写 QLAB- 后接恰好 6 位数字。"""
    number = facts["material_number"]
    if not number.observed:
        return _unavailable(number, "包装材料编号")
    if re.fullmatch(r"QLAB-[0-9]{6}", normalize_text(number.raw_value)):
        return rule_check(PASS, "材料编号格式符合 QLAB- 加 6 位数字", number)
    return rule_check(FAIL, "材料编号格式不符合 QLAB- 加 6 位数字", number)


def decide_r015(task, facts):
    """件数须为不带小数点的正整数并后接“件”。"""
    count = facts["piece_count"]
    if not count.observed:
        return _unavailable(count, "件数字段")
    match = re.fullmatch(r"([0-9]+)件", normalize_text(count.raw_value))
    if match is not None and int(match.group(1)) > 0:
        return rule_check(PASS, "件数为正整数并后接“件”", count)
    return rule_check(FAIL, "件数不是正整数加“件”的格式", count)


def _https_address(value):
    text = normalize_text(value)
    if not text.startswith("https://") or any(char.isspace() for char in text):
        return False
    try:
        parsed = urlsplit(text)
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(parsed.hostname)


def decide_r016(task, facts):
    """支持地址须为 https:// 开头且主机名非空。"""
    address = facts["support_address"]
    if not address.observed:
        return _unavailable(address, "支持地址")
    if _https_address(address.raw_value):
        return rule_check(PASS, "支持地址为 https:// 开头且主机名非空", address)
    return rule_check(FAIL, "支持地址不是有效的 https:// 地址", address)


def decide_r017(task, facts):
    """启用日和截止日须同时给出、合法且有序。"""
    start, end = facts["start_date"], facts["end_date"]
    if start.status == "absent" and end.status == "absent":
        return rule_check(NOT_APPLICABLE, "标签未给出启用日和截止日", start, end)
    if start.status == "absent" or end.status == "absent":
        return rule_check(FAIL, "只给出了启用日或截止日的一端", start, end)
    for fact in (start, end):
        if fact.observed and parse_date(fact.raw_value) is None:
            return rule_check(FAIL, "启用日或截止日不是合法日期", fact)
    if not start.observed or not end.observed:
        return rule_check(UNKNOWN, "启用日或截止日无法确认", start, end)
    begin, finish = parse_date(start.raw_value), parse_date(end.raw_value)
    if begin > finish:
        return rule_check(FAIL, "启用日晚于截止日", start, end)
    return rule_check(PASS, "启用日不晚于截止日", start, end)


def _applicability_r018(task):
    mode = task["metadata"].get("language_mode")
    if not isinstance(mode, str) or not normalize_text(mode):
        return "unknown", "缺少 language_mode"
    if normalize_text(mode) == "双语":
        return "applicable", ""
    return "not_applicable", f"language_mode={normalize_text(mode)}"


def decide_r018(task, facts):
    """双语包装须同时有中文和英文产品名称字段。"""
    chinese, english = facts["product_name_zh"], facts["product_name_en"]
    if chinese.observed and english.observed:
        return rule_check(PASS, "同时提供中文和英文产品名称", chinese, english)
    if chinese.status == "absent" or english.status == "absent":
        return rule_check(FAIL, "缺少中文或英文产品名称字段", chinese, english)
    return rule_check(UNKNOWN, "产品名称字段无法确认", chinese, english)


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
    "R013@3.0": Rule("f6f96aad468dce5ee2ad4ed434332d4fe4055dda38788701ebc7bceb24cb3212", decide_r013, {
        "material_number": Field(
            "QLAB-753826",
            "只读包装上明确标作“材料编号”的完整原文，保留大小写、连字符和前导零；"
            "完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }),
    "R014@3.0": Rule("7ec380b6471a3a7cf80092b34f44f94c1bb2c6fef86753e03f71436043d9307c", decide_r014, {
        "batch_number": Field("20320229-001", "包装中明确标作“批次号”的完整原值。保留连字符全半角、位数和前导零。"),
    }),
    "R015@3.0": Rule("aaab1b4ae7e27bc27eaada302a8613ad051ab17de7ddaa779d972093755be340", decide_r015, {
        "piece_count": Field(
            "12件",
            "只读包装上明确标作“件数”的完整原文，保留数字、小数点和单位；"
            "完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }),
    "R016@3.0": Rule("219d5f17183af3301335021df6bc6d8ddc70d0d9dcdea7892f1572828c9906a9", decide_r016, {
        "support_address": Field(
            "https://support.example.com",
            "只读包装上明确标作“支持地址”的可见文字地址；二维码本身不算地址文字。"
            "完整范围没有可见地址用 absent，遮挡或不可读用 unknown。"),
    }),
    "R017@3.0": Rule("f3fce8286fe2e0853076f3d161b8a0e2ad44264ed6b9c5b36df52b75e525d6d1", decide_r017, {
        "start_date": Field("2030-01-10", "标签上明确写出的启用日原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
        "end_date": Field("2030-12-31", "标签上明确写出的截止日原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }),
    "R018@3.0": Rule("17da9fd57ffe29a92c3edcd7a2d5b1d2b2fe0e145da104d2bf6230535679d021", decide_r018, {
        "product_name_zh": Field("示例产品名称", "双语包装上“产品名称”字段的原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
        "product_name_en": Field("Example Product Name", "双语包装上“Product Name”字段的原文；完整范围没有该字段用 absent，遮挡或不可读用 unknown。"),
    }, _applicability_r018),
}
