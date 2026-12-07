"""Turn structured observations into readable labels without changing the saved evidence."""

import json
import re


FACT_NAMES = {
    "outer_model": "外包装型号", "tag_model": "附签型号", "model_labels": "标有型号的标签",
    "number_labels": "标有材料编号的标签", "label_scan_complete": "已检查全部可见标签",
    "main_model": "包装主型号", "compatible_models": "兼容型号", "main_occluded": "主图上的目标信息被遮挡",
    "batch_number": "批次号", "front_weight": "正面标称重量", "back_weight": "背面标称重量",
    "component_rows": "证书上列出的组件", "table_scan_complete": "已检查完整组件表",
    "issued_date": "签发日期", "solid_dots": "实心点数", "inside_dots": "框内实心点数",
    "triangle_closed": "三角框闭合", "wording": "图片上的文字", "wording_scan_complete": "已检查完整可见文字",
    "main_anchors": "主图上可用来核对的文字", "supplement_views": "补图中同一处信息",
}
OBSERVATIONS = {
    "clear": "清晰可见", "observed": "已看清", "occluded": "被遮挡",
    "unreadable": "无法辨认", "missing": "未找到", "unknown": "无法确认",
}
TECHNICAL_OBSERVATION = "还有一条依据用了技术字段，可展开下方「技术细节」查看。"
FACT_FIELD = re.compile(r"^([a-z]+(?:_[a-z]+)*)[：:]\s*(.*)$", re.DOTALL)
RULE_PREFIX = re.compile(r"^[BR]\d{3}(?:@|\s+)\d+(?:\.\d+)+[：:\s]+")


def verdict_reason(reason):
    reason = RULE_PREFIX.sub("", reason, count=1)
    if reason in ("申报条件不符合：category", "申报条件不符合: category"):
        return "申报的商品类别不符合这条规则的适用条件。"
    return reason.replace("组件 ID", "组件编号")


def anchors(items):
    return "、".join(f"{name} {value}" for name, value in items)


def display_structure(field, value):
    items = json.loads(value)
    if field == "main_anchors":
        return anchors(items) or "没有看清可用于核对的文字"
    if field == "supplement_views":
        descriptions = []
        for item in items:
            text = OBSERVATIONS.get(item["target_state"], "无法确认")
            matched = anchors(item.get("anchors", []))
            descriptions.append(f"{text}（{matched}）" if matched else text)
        return "；".join(descriptions) or "没有可用补图"
    return "；".join(
        f"组件 {name}，型号 {model or '未读到'}（{OBSERVATIONS.get(state, '无法确认')}）"
        for name, model, state in items
    ) or "表中没有组件"


def evidence_fact(fact):
    match = FACT_FIELD.match(fact)
    if not match:
        return fact
    field, value = match.groups()
    name = FACT_NAMES.get(field)
    if name is None:
        return TECHNICAL_OBSERVATION if "_" in field else fact
    if field in ("main_anchors", "supplement_views", "component_rows") and value.startswith("["):
        try:
            value = display_structure(field, value)
        except (KeyError, TypeError, ValueError):
            return TECHNICAL_OBSERVATION
    display_value = {"True": "是", "False": "否"}.get(value, value)
    return f"{name}：{display_value}"
