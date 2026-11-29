"""F01 实拍证据完整性。R005 核对主图遮挡和补图身份。"""

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model, normalize_text
from .rule_definition import Field, Rule, nonempty_strings, raw_value, rule_check


def _anchors(pairs):
    result = {}
    for name, value in pairs:
        name = normalize_text(name)
        value = normalize_model(value) if name == "型号" else normalize_text(value)
        result.setdefault(name, set()).add(value)
    return result


def _association(primary, candidate):
    """比较共有业务锚点。当前单个无冲突的共同锚点即可建立关联。"""
    left, right = _anchors(primary), _anchors(candidate)
    common = left.keys() & right.keys()
    if not common or any(len(left[name]) != 1 or len(right[name]) != 1 for name in common):
        return UNKNOWN
    if any(left[name] != right[name] for name in common):
        return FAIL
    return PASS


def decide_r005(task, facts):
    """核对主图遮挡，以及是否存在同一目标字段的无遮挡补图。"""
    covered, primary, views = (facts[name] for name in ("main_occluded", "main_anchors", "supplement_views"))
    if raw_value(covered) is False:
        return rule_check(PASS, "主视图目标字段未被遮挡", covered)
    if covered.status == "absent" and primary.observed:
        target = task["metadata"].get("target_field")
        same_view = {(s.material_id, s.page_index) for s in covered.sources} & {
            (s.material_id, s.page_index) for s in primary.sources
        }
        if isinstance(target, str) and same_view and normalize_text(target) in _anchors(primary.raw_value):
            return rule_check(PASS, "同一主视图已读到目标字段，且确认无目标遮挡", covered, primary)
    if raw_value(covered) is not True:
        return rule_check(UNKNOWN, "无法确认主视图目标字段是否被遮挡", covered)
    if views.status == "absent" or (views.observed and not views.raw_value):
        return rule_check(FAIL, "主视图目标被遮挡，确认没有补图", covered, views)
    if not views.observed:
        return rule_check(UNKNOWN, "目标已遮挡，补图范围无法确认", covered, views)
    uncertain = False
    for view in views.raw_value:
        association = _association(raw_value(primary) or (), view["anchors"])
        state = view["target_state"]
        if association == PASS and state == "clear":
            return rule_check(PASS, "同一目标字段有无遮挡补图", covered, primary, views)
        uncertain |= (association == UNKNOWN and state == "clear") or (association != FAIL and state == "unknown")
    if uncertain:
        return rule_check(UNKNOWN, "无法确认补图是否是同一字段的无遮挡视图", covered, primary, views)
    return rule_check(FAIL, "已检查的补图没有同一字段的无遮挡视图", covered, primary, views)


def _pairs(pairs):
    return all(isinstance(pair, list) and len(pair) == 2 and nonempty_strings(pair) for pair in pairs)


def _supplements(views):
    return all(isinstance(view, dict) and set(view) == {"target_state", "anchors"}
               and view["target_state"] in ("clear", "occluded", "absent", "unknown")
               and isinstance(view["anchors"], list) and _pairs(view["anchors"]) for view in views)


RULES = {
    "R005@3.0": Rule("b858d84d56f3e52b86a74b173e285cb0e22ca68327be305b1f39335cd4d134ae", decide_r005, {
        "main_occluded": Field(True, "主视图目标字段是否被可见遮挡块覆盖。有材料上下文明确主视图时按上下文。若同一检查面有清楚视图和目标被遮挡的视图，且未指定主次，以显示目标被盖的那一页作为需要补证的主视图，其他作为补图。照片顺序不代表主次。"),
        "main_anchors": Field([["材料编号", "示例编号"]], "主视图目标标签上清晰可读的业务字段和值。字段名只用“型号”“材料编号”等原文键。不要使用档案号、运输记录、批次备注。", _pairs),
        "supplement_views": Field([{"target_state": "clear", "anchors": [["材料编号", "示例编号"]]}],
                                  "逐一记录补图的目标状态 clear、occluded、absent 或 unknown，及对应候选标签上可读的业务锚点 [字段名, 原值]。没有补图时返回空列表，引用检查过的主视图。", _supplements, 2),
    }),
}
