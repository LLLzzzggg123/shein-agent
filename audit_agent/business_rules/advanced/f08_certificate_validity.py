"""F08 证明文件结构与时效。R043–R048 核对证书字段、有效期和作废状态。"""

import re

from ..capabilities import field_availability
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model, normalize_text, parse_date
from .rule_definition import Field, Rule, rule_check


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def _date_value(fact):
    return parse_date(fact.raw_value) if fact.observed else None


def decide_r043(task, facts):
    """证明文件首页必须有非空材料编号字段。"""
    number = facts["first_page_material_number"]
    if number.observed:
        return rule_check(PASS, "证明文件首页有非空材料编号", number)
    return _unavailable(number, "证明文件首页材料编号")


def decide_r044(task, facts):
    """有效日期须合法有序，且审核基准日位于闭区间。"""
    start, end = facts["start_date"], facts["end_date"]
    review = parse_date(task["review_date"])
    if review is None:
        return rule_check(UNKNOWN, "审核基准日无法确认", start, end)
    if start.observed and _date_value(start) is None:
        return rule_check(FAIL, "证明文件有效起始日不是合法日期", start)
    if end.observed and _date_value(end) is None:
        return rule_check(FAIL, "证明文件有效截止日不是合法日期", end)
    if start.status == "absent" or end.status == "absent":
        return rule_check(FAIL, "证明文件缺少有效起始日或截止日", start, end)
    if not start.observed or not end.observed:
        return rule_check(UNKNOWN, "证明文件有效期无法确认", start, end)
    begin, finish = _date_value(start), _date_value(end)
    if begin > finish:
        return rule_check(FAIL, "有效起始日晚于有效截止日", start, end)
    if not begin <= review <= finish:
        return rule_check(FAIL, "审核基准日不在证明有效期内", start, end)
    return rule_check(PASS, "有效日期合法、有序且覆盖审核基准日", start, end)


def _model_list(value):
    return bool(value) and all(isinstance(item, str) and item.strip() for item in value)


def _non_explicit(value):
    text = normalize_text(value)
    lowered = text.lower()
    return ("*" in text or "全部" in text or "系列" in text
            or bool(re.search(r"(?<![a-z0-9])all(?![a-z0-9])", lowered)))


def decide_r045(task, facts):
    """覆盖型号必须逐项列出并包含申报型号。"""
    covered = facts["covered_models"]
    declared = task["metadata"].get("declared_model")
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少明确的申报型号", covered)
    if covered.status == "absent":
        return rule_check(FAIL, "证明文件未列出覆盖型号", covered)
    if not covered.observed:
        return rule_check(UNKNOWN, "证明文件覆盖型号无法确认", covered)
    models = [normalize_model(item) for item in covered.raw_value]
    if any(_non_explicit(item) for item in covered.raw_value):
        return rule_check(FAIL, "覆盖型号使用通配符、系列名或全部型号", covered)
    if normalize_model(declared) not in models:
        return rule_check(FAIL, "覆盖型号未包含申报型号", covered)
    return rule_check(PASS, "覆盖型号逐项列出且包含申报型号", covered)


def decide_r046(task, facts):
    """清晰作废标记优先拒绝；模糊标记保留未知。"""
    voided = facts["voided"]
    if voided.observed:
        if voided.raw_value:
            return rule_check(FAIL, "证明文件出现清晰作废标记", voided)
        return rule_check(PASS, "证明文件没有作废标记", voided)
    if voided.status == "absent":
        return rule_check(PASS, "完整检查范围未见作废标记", voided)
    return rule_check(UNKNOWN, "作废标记无法确认", voided)


def decide_r047(task, facts):
    """证明文件版本须与任务要求的版本完全一致。"""
    version = facts["document_version"]
    required = task["metadata"].get("required_document_version")
    if not isinstance(required, str) or not normalize_text(required):
        return rule_check(UNKNOWN, "缺少要求的证明文件版本", version)
    if not version.observed:
        return _unavailable(version, "证明文件版本")
    if normalize_text(version.raw_value) == normalize_text(required):
        return rule_check(PASS, "证明文件版本与申报要求一致", version)
    return rule_check(FAIL, "证明文件版本与申报要求不一致", version)


def decide_r048(task, facts):
    """先处理签发与撤回日期冲突，再应用撤回和有效期边界。"""
    issued, start, end = (facts[name] for name in ("issued_date", "start_date", "end_date"))
    withdrawal_raw = task["metadata"].get("withdrawal_date")
    withdrawal = parse_date(withdrawal_raw) if isinstance(withdrawal_raw, str) else None
    review_date, issued_date = parse_date(task["review_date"]), _date_value(issued)
    if withdrawal is None or review_date is None or issued_date is None:
        return rule_check(UNKNOWN, "撤回日、审核日或签发日无法确认，不能排除日期冲突", issued)
    if withdrawal < issued_date:
        return rule_check(UNKNOWN, f"撤回日 {withdrawal} 早于证明签发日", issued)
    if review_date >= withdrawal:
        return rule_check(FAIL, f"审核基准日 {review_date} 在撤回日 {withdrawal} 当天或之后", issued)

    begin, finish = _date_value(start), _date_value(end)
    if any(f.status == "absent" or (f.observed and _date_value(f) is None) for f in (start, end)):
        return rule_check(FAIL, "证明有效日期明确缺失或不合法", start, end)
    if (begin and review_date < begin) or (finish and review_date > finish):
        return rule_check(FAIL, "审核基准日明确不在证明有效期内", start, end)
    if begin is None or finish is None:
        return rule_check(UNKNOWN, "早于撤回日，但证明有效期无法确认", start, end)
    if begin > finish:
        return rule_check(FAIL, "证明有效起始日晚于有效截止日", start, end)
    return rule_check(PASS, "审核基准日早于撤回日且位于证明有效期内", issued, start, end)


RULES = {
    "R043@3.0": Rule("5d728f8f29ae7a6679ad95dcf0ab085ad045278336d480b6748a31388aea0e88", decide_r043, {
        "first_page_material_number": Field(
            "QLAB-000001",
            "只读证明文件首页明确标作“材料编号”的字段原文；文件名、二维码、页脚流水号不算。"
            "首页完整可见但没有该字段用 absent。"),
    }),
    "R044@3.0": Rule("744993b8d1d6cbd9713b7e9a84a9178d415aeb2a5ffd9a133007882d7beb9767", decide_r044, {
        "start_date": Field("2030-01-10", "证明文件明确写出的有效起始日原文。"),
        "end_date": Field("2030-12-31", "证明文件明确写出的有效截止日原文。"),
    }),
    "R045@3.0": Rule("e70aee7c40be5ac4bcb97e8d95725e2ed109ff504b1904bcc735b1802d177bbc", decide_r045, {
        "covered_models": Field(
            ["EDU-753"],
            "逐项抄录证明文件“覆盖型号”中列出的完整型号。通配符、系列名或“全部型号”仍按原文抄录；"
            "字段缺失用 absent，遮挡或列表不完整用 unknown。",
            _model_list),
    }),
    "R046@3.0": Rule("06ddfc1e6a803d2e447f1e7e4b6410cd483279d7dbf072576bd5969819d2b8cc", decide_r046, {
        "voided": Field(True, "证明文件是否出现清晰“作废”标记。完整可见没有标记用 false；模糊到无法确认是否作废用 unknown。"),
    }),
    "R047@3.0": Rule("c76aad15fb8ab87595c521e0e572c5d2709918ec6e48e3324ce640b6ac82f949", decide_r047, {
        "document_version": Field("V2", "证明文件明确写出的版本原文。"),
    }),
    "R048@3.0": Rule("e256d8ad10659ca1770f0c678fe2233f5a50a1bfe3e04690dd33f1b9573169cf", decide_r048, {
        "issued_date": Field("2030-01-01", "证明文件明确写出的签发日原文。"),
        "start_date": Field("2030-01-10", "证明有效起始日原文。"),
        "end_date": Field("2030-12-31", "证明有效截止日原文。"),
    }),
}
