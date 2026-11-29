"""F05 图形与视觉关系。R026 核对三角框和实心点。"""

from ..checks import FAIL, PASS, UNKNOWN
from .rule_definition import Field, Rule, raw_value, rule_check


def decide_r026(task, facts):
    """组合三角框闭合状态、实心点总数和框内点数。"""
    frame, count, inside = (facts[name] for name in ("triangle_closed", "solid_dots", "inside_dots"))
    if frame.status == "absent" or raw_value(frame) is False:
        return rule_check(FAIL, "确认缺少闭合的三角形边框", frame)
    if count.status == "absent" or (count.observed and count.raw_value != 1):
        return rule_check(FAIL, "标志区域的实心点数量不等于一个", count)
    if raw_value(count) == 1 and (raw_value(inside) == 0 or (inside.status == "absent" and raw_value(frame) is True)):
        return rule_check(FAIL, "唯一实心点在三角框之外", count, inside)
    if raw_value(frame) is True and raw_value(count) == 1 and raw_value(inside) == 1:
        return rule_check(PASS, "闭合三角形里恰有一个实心点", frame, count, inside)
    return rule_check(UNKNOWN, "三角边框、实心点数量或点的位置无法确认", frame, count, inside)


def _nonnegative(value):
    return value >= 0


RULES = {
    "R026@3.0": Rule("2a57d61744e2b0c9112712d32972d3c750bbcedbc1ee95a7ff33619cd2f54ed3", decide_r026, {
        "triangle_closed": Field(True, "指定标志是否确有闭合三角形边框。遮挡或边界看不清填未知状态。"),
        "solid_dots": Field(2, "标志区域内实际看到的全部实心点数量，包含框外的点。完整无点填 0，遮挡妨碍计数时填未知状态。", _nonnegative),
        "inside_dots": Field(1, "实际完整位于三角框内的实心点数量。点与框的位置无法辨认时填未知状态。", _nonnegative),
    }),
}
