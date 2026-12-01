"""F09 核验跨材料编号、组件关系、数值区间和文件冲突。"""

import re

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model, normalize_text
from .rule_definition import (
    Field, Rule, declaration, facts_from_roles, material_context, maybe_bool, maybe_text,
    raw_value, record_field, recorded_pages, rule_check, text_value,
)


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


def _scoped_value(task, fact, role):
    return raw_value(fact) if facts_from_roles(task, fact, role) else None


def _confirmed_missing(task, fact, role):
    return fact.status == "absent" and facts_from_roles(task, fact, role)


def decide_r049(task, facts):
    """分别核对包装、证明首页及任务申报的材料编号。"""
    packaging, certificate = (facts[name] for name in ("package_material_number", "certificate_front_number"))
    values = (
        text_value(declaration(task, "declared_material_number")),
        text_value(_scoped_value(task, packaging, "package_photos")),
        text_value(_scoped_value(task, certificate, "certificate_pages")),
    )
    if len({value for value in values if value is not None}) > 1:
        return rule_check(FAIL, "已确认的材料编号存在跨源不一致", packaging, certificate)
    if None not in values:
        return rule_check(PASS, "包装、证明首页和申报的材料编号三方一致", packaging, certificate)
    if (_confirmed_missing(task, packaging, "package_photos")
            or _confirmed_missing(task, certificate, "certificate_pages")):
        return rule_check(FAIL, "已检查的规定材料位置确认缺少材料编号", packaging, certificate)
    return rule_check(UNKNOWN, "三路材料编号尚无法完整核对", packaging, certificate)


def _nonnegative_integer(value):
    value = text_value(value)
    if value is not None and re.fullmatch(r"[0-9]+", value):
        return value.lstrip("0") or "0"
    return None


def _integer_key(value):
    # 比较精确的十进制字符串，保留任意长度编号。
    return len(value), value


def decide_r051(task, facts):
    """依据证明文件的上下界比较包装上的非负整数批次。"""
    batch, lower, upper = (facts[k] for k in ("package_batch_digits", "certificate_lower", "certificate_upper"))
    batch_text = _scoped_value(task, batch, "package_photos")
    value = _nonnegative_integer(batch_text)
    if (batch_text is not None and value is None) or _confirmed_missing(task, batch, "package_photos"):
        return rule_check(FAIL, "包装批次缺失或不是非负整数", batch)
    low = _nonnegative_integer(_scoped_value(task, lower, "certificate_pages"))
    high = _nonnegative_integer(_scoped_value(task, upper, "certificate_pages"))
    if None in (value, low, high) or _integer_key(low) > _integer_key(high):
        return rule_check(UNKNOWN, "批次或证明区间无法核对", batch, lower, upper)
    inside = _integer_key(low) <= _integer_key(value) <= _integer_key(high)
    return rule_check(PASS if inside else FAIL, "核对包装批次是否在证明闭区间内", batch, lower, upper)


def decide_r052(task, facts):
    """按申报型号查号入座，再比包装规格。"""
    package, rows, scan = (facts[k] for k in ("package_specification", "model_spec_rows", "model_spec_scan_complete"))
    declared = text_value(declaration(task, "declared_model"))
    if declared is None:
        return rule_check(UNKNOWN, "任务申报型号无法确认", rows)
    target = normalize_model(declared)
    matched = set()
    uncertain = rows.status not in ("observed", "absent")
    for material, row in recorded_pages(task, rows):
        if material["role"] != "certificate_pages":
            uncertain = True
            continue
        model, specification = text_value(row["model"]), text_value(row["specification"])
        if model is None:
            uncertain = True
        elif normalize_model(model) == target:
            if specification is None:
                uncertain = True
            else:
                matched.add(specification)
    complete = raw_value(scan) is True and facts_from_roles(task, scan, "certificate_pages")
    package_spec = text_value(_scoped_value(task, package, "package_photos"))
    if len(matched) > 1:
        return rule_check(UNKNOWN, "证明给同一目标型号列出了冲突规格", rows)
    if matched and package_spec is not None and package_spec not in matched:
        return rule_check(FAIL, "申报型号所在证明记录与包装规格不同", package, rows)
    if _confirmed_missing(task, package, "package_photos") or (complete and not uncertain and not matched):
        return rule_check(FAIL, "确认缺少包装规格或证明中的申报型号记录", package, rows, scan)
    if package_spec in matched and complete and not uncertain:
        return rule_check(PASS, "申报型号对应证明规格与包装一致", package, rows)
    return rule_check(UNKNOWN, "无法核对申报型号与包装的规格对应关系", package, rows, scan)


def decide_r053(task, facts):
    """对两个文字锚点分别校验来源和等值关系。"""
    fields = (
        ("package_anchor_model", "appendix_anchor_model", normalize_model),
        ("package_anchor_number", "appendix_anchor_number", normalize_text),
    )
    support = tuple(facts[key] for left, right, _ in fields for key in (left, right))
    unresolved = False
    for left, right, normalize in fields:
        package, appendix = facts[left], facts[right]
        a = _scoped_value(task, package, "package_photos")
        b = _scoped_value(task, appendix, "certificate_pages")
        if a is not None and b is not None:
            if normalize(a) != normalize(b):
                return rule_check(FAIL, "包装与证明附图的文字锚点不一致", package, appendix)
        elif (_confirmed_missing(task, package, "package_photos")
              or _confirmed_missing(task, appendix, "certificate_pages")):
            return rule_check(FAIL, "确认规定位置缺少必要文字锚点", package, appendix)
        else:
            unresolved = True
    if unresolved:
        return rule_check(UNKNOWN, "有文字锚点尚未能核对", *support)
    return rule_check(PASS, "包装实拍与证明附图的主型号及材料编号均匹配", *support)


def decide_r054(task, facts):
    """保留两份独立未作废证明的同号异名冲突。"""
    records, scan = facts["certificate_identity_rows"], facts["certificate_identity_scan_complete"]
    active = {}
    uncertain = records.status not in ("observed", "absent")
    for material, row in recorded_pages(task, records):
        if material["role"] != "certificate_pages":
            uncertain = True
            continue
        if row["voided"] is True:
            continue
        number, contact = (text_value(row[key]) for key in ("number", "contact"))
        if row["voided"] is not False or number is None or contact is None:
            uncertain = True
            continue
        context = material_context(task, material)
        identity = text_value(context.get("document_id")) or text_value(row["document"])
        if identity is None:
            uncertain = True
            continue
        by_document = active.setdefault(number, {})
        if any(other_id != identity and other_contact != contact
               for other_id, other_contact in by_document.items()):
            return rule_check(UNKNOWN, "两份未作废证明材料编号相同、联系方不同", records)
        if identity in by_document and by_document[identity] != contact:
            uncertain = True
        by_document[identity] = contact
    if not uncertain and raw_value(scan) is True and facts_from_roles(task, scan, "certificate_pages"):
        return rule_check(PASS, "已检查证明未见未作废文件之间的同号异名冲突", records, scan)
    return rule_check(UNKNOWN, "文件分组、作废状态、编号或联系方未能核全", records, scan)


RULES.update({
    "R049@3.0": Rule("04585d3cb681c8fb1487c5e83ee25fbf7ef92da6b76bc219143f49ad725d5317", decide_r049, {
        "package_material_number": Field("示例包装编号", "只从外包装实拍抄写包装的材料编号原文，引用实际原图。"),
        "certificate_front_number": Field("示例证明编号", "只从证明文件首页抄写材料编号原文。参考材料用途和可见页面内容识别首页，材料提交顺序不是证明页序。不要抄证明上的档案号或其他编号。", example_page=2),
    }),
    "R051@3.0": Rule("788bc5b925c77b8100cae314729493bc643de9faebb657c63b27912d7ef962b2", decide_r051, {
        "package_batch_digits": Field("0004", "从包装抄写批次号的完整原文，包括前导零及实际看到的任何符号。"),
        "certificate_lower": Field("4", "只抄写证明所示批次允许区间的起点原文。", example_page=2),
        "certificate_upper": Field("8", "只抄写证明所示批次允许区间的终点原文。", example_page=2),
    }),
    "R052@3.0": Rule("28ec83c2ade3b9f12ffbfe6938691102de54d27d1a1dd1333cf2c5f6a509f97a", decide_r052, {
        "package_specification": Field("大号", "只抄写外包装上明确标为规格的值。"),
        "model_spec_rows": record_field({"model": "SAMPLE-1", "specification": "小号"},
            "逐行抄写证明里绑定的型号和规格，任一单元格不可读用 null 并保留该行；矩阵按实际配对标记取证。", {
                "model": maybe_text, "specification": maybe_text,
            }),
        "model_spec_scan_complete": Field(True, "证明的型号与规格对应区域全部查看、没有遗漏候选行时才填 true。"),
    }),
    "R053@3.0": Rule("aa5ff426363f663b8a2acda976dbc5d87a577459d3a622c9854645343ae336cd", decide_r053, {
        "package_anchor_model": Field("样例型号甲", "只抄写包装实拍上的主型号。"),
        "package_anchor_number": Field("样例编号甲", "只抄写包装实拍上的材料编号。"),
        "appendix_anchor_model": Field("样例型号乙", "只抄写证明文件所附图里实际可读的主型号。缺少该锚点与附图区域不可读要区分。", example_page=2),
        "appendix_anchor_number": Field("样例编号乙", "只抄写证明文件所附图里实际可读的材料编号。不要使用图外的档案号。", example_page=2),
    }),
    "R054@3.0": Rule("17696a7558c003a11aa80f911b9264fd3240fea6e8de5545a89c3381f3dd6814", decide_r054, {
        "certificate_identity_rows": record_field(
            {"document": "D1", "number": "样例材料编号", "contact": "样例联系方", "voided": False},
            "每份独立证明用不同 document 标识。同一实体的补拍和多页共用 document；相同编号本身不能合并实体。"
            "抄材料编号和联系方原文。voided 写 true/false 表示确认作废/未作废，状态或字段不可确认用 null。", {
                "document": maybe_text, "number": maybe_text, "contact": maybe_text, "voided": maybe_bool,
            }),
        "certificate_identity_scan_complete": Field(True, "确认已检查所有证明、没有遗漏文件时填 true。"),
    }),
})
