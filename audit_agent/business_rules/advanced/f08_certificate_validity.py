"""F08 证明文件结构与时效。R048 核对签发、撤回和有效期。"""

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import parse_date
from .rule_definition import Field, Rule, rule_check


def _date_value(fact):
    return parse_date(fact.raw_value) if fact.observed else None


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
    "R048@3.0": Rule("e256d8ad10659ca1770f0c678fe2233f5a50a1bfe3e04690dd33f1b9573169cf", decide_r048, {
        "issued_date": Field("2030-01-01", "证明文件明确写出的签发日原文。"),
        "start_date": Field("2030-01-10", "证明有效起始日原文。"),
        "end_date": Field("2030-12-31", "证明有效截止日原文。"),
    }),
}
