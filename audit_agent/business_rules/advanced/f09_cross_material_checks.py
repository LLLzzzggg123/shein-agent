"""F09 跨材料关系核验。R050 核对组件 ID 和型号配对。"""

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model, normalize_text
from .rule_definition import Field, Rule, raw_value, rule_check


def decide_r050(task, facts):
    """逐行核对组件 ID 与型号，区分缺行、错配和不可读单元格。"""
    rows, scan = facts["component_rows"], facts["table_scan_complete"]
    declared = task["metadata"].get("declared_components")
    if not isinstance(declared, list) or not declared or not all(
        isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k].strip()
                                      for k in ("component_id", "model")) for item in declared
    ):
        return rule_check(UNKNOWN, "无法确认申报组件清单", rows)
    expected = {normalize_text(item["component_id"]): normalize_model(item["model"]) for item in declared}
    if len(expected) != len(declared):
        return rule_check(UNKNOWN, "申报组件 ID 存在重复", rows)
    seen = set()
    unknown_id, unreadable_value = False, False
    for component_id, model, state in raw_value(rows) or ():
        # 矩阵里已确认没有标记的候选格不是证明配对。
        if state == "absent" and model is not None:
            continue
        if component_id is None:
            unknown_id = True
            continue
        component_id = normalize_text(component_id)
        if component_id not in expected or component_id in seen:
            return rule_check(FAIL, f"证明组件 ID {component_id} 多出或重复", rows)
        seen.add(component_id)
        if state == "absent" or (state == "observed" and normalize_model(model) != expected[component_id]):
            return rule_check(FAIL, f"组件 {component_id} 的型号缺失或与申报配对不同", rows)
        unreadable_value |= state != "observed"
    complete = raw_value(scan) is True and (rows.observed or rows.status == "absent")
    if complete and not unknown_id and seen != set(expected):
        return rule_check(FAIL, "完整证明组件表缺少申报组件", rows, scan)
    if not complete or unknown_id or unreadable_value:
        return rule_check(UNKNOWN, "证明组件表有未确认的行或单元格", rows, scan)
    return rule_check(PASS, "证明的组件 ID 与型号逐项一致", rows, scan)


def _rows(rows):
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            return False
        component_id, model, state = row
        if component_id is not None and (not isinstance(component_id, str) or not component_id.strip()):
            return False
        if state not in ("observed", "absent", "unreadable", "occluded", "unknown"):
            return False
        if state == "observed" and (not isinstance(model, str) or not model.strip()):
            return False
        if state != "observed" and model is not None and (
            state != "absent" or not isinstance(model, str) or not model.strip()
        ):
            return False
    return True


RULES = {
    "R050@3.0": Rule("d1abe0f8a1dad48b69a97161d8e7f93fcac1649ab4dda0e075e21b872e888188", decide_r050, {
        "component_rows": Field([["示例组件", "示例型号", "observed"], ["第二组件", None, "occluded"]],
                                "返回 [组件ID, 型号原文, 型号状态]。普通表按实体逐行读。矩阵由行列交点的黑点或勾选标记决定配对，只输出有标记的配对，不能按标题的顺序猜配对。整行清楚且无配对才输出 [ID,null,absent]，整行或关键格被遮挡用 occluded。ID 难辨填 null。", _rows),
        "table_scan_complete": Field(True, "完整表格及行范围全部可确认才填 true。值模糊仍须保留能确认存在的行。"),
    }),
}
