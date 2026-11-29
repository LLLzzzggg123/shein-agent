"""可由规则组合使用的字段、数值和关系判断。"""

from .checks import FAIL, PASS, UNKNOWN


def field_availability(fact):
    """将已读、确认缺失和证据不足转换为不同的检查状态。"""
    if fact.observed:
        return PASS
    return FAIL if fact.status == "absent" else UNKNOWN


def within_relative_difference(left, right, *, percent):
    """在同一单位下比较差值与较大值的指定百分比。"""
    return abs(left - right) * 100 <= max(left, right) * percent


def share_group(left_ids, right_ids):
    """字段是否明确归到至少一个共同的有来源分组。"""
    return not set(left_ids).isdisjoint(right_ids)
