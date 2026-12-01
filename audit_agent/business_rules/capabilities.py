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


def coordinate_in_scale(value, maximum):
    """判断归一化坐标是否合法，同时排除布尔值和非有限数。"""
    return type(value) in (int, float) and 0 <= value <= maximum


def maybe_image_box(value):
    """模型返回相对原图 0 至 1000 的边框。"""
    return value is None or (
        isinstance(value, list) and len(value) == 4
        and all(coordinate_in_scale(item, 1000) for item in value)
        and value[0] < value[2] and value[1] < value[3]
    )


def segment_crosses_box(start, end, box):
    """用参数区间求交。只碰到边界、没有进入字段区域不算穿过。"""
    low, high = 0, 1
    for axis in range(2):
        origin = start[axis]
        step = end[axis] - origin
        minimum, maximum = box[axis], box[axis + 2]
        if step == 0:
            if not minimum < origin < maximum:
                return False
            continue
        left, right = sorted(((minimum - origin) / step, (maximum - origin) / step))
        low, high = max(low, left), min(high, right)
        if low >= high:
            return False
    return True
