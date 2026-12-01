"""F04 核验包装检查面、标签载体和开封切线。"""

import re

from ..capabilities import coordinate_in_scale, maybe_image_box, segment_crosses_box, share_group
from ..checks import FAIL, PASS, UNKNOWN
from .rule_definition import (
    Field, Rule, declaration, facts_from_roles, material_context, maybe_bool,
    raw_value, record_field, recorded_pages, rule_check,
)


def decide_r021(task, facts):
    """根据两个字段的标签 ID 与边界检查状态判断是否同标签。"""
    models, numbers, scan = (facts[name] for name in ("model_labels", "number_labels", "label_scan_complete"))
    if raw_value(models) and raw_value(numbers) and share_group(models.raw_value, numbers.raw_value):
        return rule_check(PASS, "型号和材料编号属于同一张可辨边界的标签", models, numbers)
    if (models.status == "absent" or numbers.status == "absent"
        or (models.observed and numbers.observed and raw_value(scan) is True)):
        return rule_check(FAIL, "确认缺少所需字段或两个字段分属不同标签", models, numbers, scan)
    return rule_check(UNKNOWN, "标签边界或字段归属无法确认", models, numbers, scan)


def _label_ids(value):
    return bool(value) and all(isinstance(item, str) and re.fullmatch(r"L[1-9][0-9]*", item) for item in value)


RULES = {
    "R021@3.0": Rule("5a44cbd4ca2ca81ceca3e1a6130d7324d597b1e8cc0a36adae3e8c84ebe565ca", decide_r021, {
        "model_labels": Field(["L1"], "先按真实边框给独立标签编号 L1、L2、L3。列出包含“型号”字段的标签编号，禁止返回字段文本或型号原值。边界不清用 unknown。", _label_ids),
        "number_labels": Field(["L1"], "列出包含“材料编号”字段的标签编号 L1、L2 等，须与 model_labels 共用同一套边框编号。两字段在同一个独立边框内才给相同编号。禁止输出材料编号原值。", _label_ids),
        "label_scan_complete": Field(True, "全部相关标签边界及需要检查的字段范围可确认才填 true。"),
    }),
}


def _front_package(task, material):
    return (material["role"] == "package_photos"
            and material_context(task, material).get("face_id") == "front")


def _precheck_r019(task):
    package = [m for m in task["materials"] if m["role"] == "package_photos"]
    if not package or all(material_context(task, m).get("face_id") not in (None, "front") for m in package):
        return rule_check(UNKNOWN, "未提交指定包装正面视图")


def decide_r019(task, facts):
    """核对主型号标签的位置，不额外要求读出型号值。"""
    views = facts["front_model_label_views"]
    complete = set()
    candidates = {m["material_id"] for m in task["materials"] if m["role"] == "package_photos"
                  and material_context(task, m).get("face_id") in (None, "front")}
    for material, row in recorded_pages(task, views):
        if material["material_id"] in candidates and (row["front"] is True or _front_package(task, material)):
            if row["main_label"] is True:
                return rule_check(PASS, "指定包装正面有主型号标签", views)
            if row["main_label"] is False:
                complete.add(material["material_id"])
    if candidates and candidates <= complete:
        return rule_check(FAIL, "指定包装正面检查完整但无主型号标签", views)
    return rule_check(UNKNOWN, "缺少包装正面或主型号标签位置无法确认", views)


def decide_r020(task, facts):
    """序列号标记必须位于商品本体并固定。"""
    marks = facts["body_serial_mark"]
    body = {m["material_id"] for m in task["materials"] if m["role"] == "product_photos"}
    checked = {source.material_id for source in marks.sources}
    compatible = facts_from_roles(task, marks, "product_photos", "package_photos")
    if compatible and marks.observed:
        return rule_check(PASS, "商品本体有直接标记或固定的序列号", marks)
    if compatible and marks.status == "absent" and body and body <= checked:
        return rule_check(FAIL, "检查完整的商品本体无规定序列号标记", marks)
    return rule_check(UNKNOWN, "商品本体或序列号标记位置尚无法确认", marks)


def _package_size(task):
    value = declaration(task, "package_longest_edge_mm")
    return value if type(value) in (int, float) and 0 < value < float("inf") else None


def _precheck_r022(task):
    if _package_size(task) is None:
        return rule_check(UNKNOWN, "缺少可核对的申报包装最长边")


def decide_r022(task, facts):
    """按 80 mm 的严格边界检查编号载体。"""
    size = _package_size(task)
    if size is None:
        return _precheck_r022(task)
    package, tags, scan = (facts[k] for k in ("outer_package_number", "fixed_number_tags", "carrier_scan_complete"))
    valid_outer = facts_from_roles(task, package, "package_photos")
    if valid_outer and package.observed:
        return rule_check(PASS, "可见编号位于外包装", package)
    if size >= 80 and valid_outer and package.status == "absent":
        return rule_check(FAIL, "最长边至少 80 mm，已确认外包装无编号", package, tags)
    unresolved_tag = tags.status not in ("observed", "absent")
    if size < 80:
        for material, row in recorded_pages(task, tags):
            if material["role"] not in ("package_photos", "product_photos", "tag_photos"):
                unresolved_tag = True
                continue
            if row["number_visible"] is True and row["fixed"] is True:
                return rule_check(PASS, "最长边小于 80 mm，固定附签有可见编号", tags)
            unresolved_tag |= False not in (row["number_visible"], row["fixed"])
        if valid_outer and package.status == "absent" and not unresolved_tag and raw_value(scan) is True:
            return rule_check(FAIL, "完整检查后，外包装及固定附签均无合格编号", package, tags, scan)
    return rule_check(UNKNOWN, "编号载体或固定情况无法确认", package, tags, scan)


def _cut_segments(task):
    markers = declaration(task, "opening_cut_lines")
    if not isinstance(markers, list) or not markers:
        return None
    by_material = {}
    known = {m["material_id"] for m in task["materials"]}
    for mark in markers:
        if not isinstance(mark, dict):
            return None
        key, start, end = (mark.get(k) for k in ("material_id", "start", "end"))
        if not isinstance(key, str) or key not in known or start == end:
            return None
        if not all(isinstance(point, list) and len(point) == 2
                   and all(coordinate_in_scale(v, 1) for v in point) for point in (start, end)):
            return None
        by_material.setdefault(key, []).append(([v * 1000 for v in start], [v * 1000 for v in end]))
    return by_material


def decide_r023(task, facts):
    """切线与同一材料同一标签内的字段边框求交。"""
    labels, scan = facts["cut_label_fields"], facts["cut_label_scan_complete"]
    segments = _cut_segments(task)
    if segments is None:
        return rule_check(UNKNOWN, "任务指定的开封切线无法核对", labels)
    seen, uncertain = set(), False
    for material, row in recorded_pages(task, labels):
        key = material["material_id"]
        if key not in segments:
            continue
        seen.add(key)
        if row["paired"] is True:
            boxes = (row["model_box"], row["number_box"])
            if any(segment_crosses_box(a, b, box) for a, b in segments[key] for box in boxes if box):
                return rule_check(FAIL, "开封切线穿过同一标签的规定文字字段", labels)
            uncertain |= None in boxes
        elif row["paired"] is None:
            uncertain = True
    if not uncertain and raw_value(scan) is True and set(segments) <= seen:
        return rule_check(PASS, "开封切线未穿过需保护的文字区域", labels, scan)
    return rule_check(UNKNOWN, "无法核全切线与同标签字段文字边界", labels, scan)


def decide_r024(task, facts):
    """在标准正视图比较标志中心与展示面水平中线。"""
    regions = facts["display_center_regions"]
    outcomes = set()
    for material, row in recorded_pages(task, regions):
        context = material_context(task, material)
        if (material["role"] != "package_photos" or context.get("face_id") not in (None, "front")
                or context.get("is_standard_front_view") is False or row["standard"] is not True):
            continue
        panel, mark = row["display_box"], row["mark_box"]
        if panel and mark:
            outcomes.add(mark[1] + mark[3] <= panel[1] + panel[3])
    if len(outcomes) == 1:
        is_upper = outcomes.pop()
        return rule_check(PASS if is_upper else FAIL, "比较标志中心与展示面水平中线", regions)
    return rule_check(UNKNOWN, "缺少标准正视图的可靠边界或中心位置", regions)


RULES.update({
    "R019@3.0": Rule("7112e252c45361ed75d0c64b04f9645a6ebb8b6e86c93a998f796b9acd2b2072", decide_r019, {
        "front_model_label_views": record_field({"front": True, "main_label": True},
            "逐张判断是否为任务指定包装正面。main_label 只判断主型号标签在此面的位置身份，不要求读出具体值。"
            "完整清晰查看该面仍没有标签才填 false；版面或标签身份不清填 null。", {
                "front": maybe_bool, "main_label": maybe_bool,
            }),
    }, precheck=_precheck_r019),
    "R020@3.0": Rule("076189781e9b198af2443ab95731bfccb1a22079d582ae06b0d234d8525334a3", decide_r020, {
        "body_serial_mark": Field("序列号：示例编号", "优先查看用途 product_photos，即模拟商品本体。找直接印在本体上或固定在本体上的序列号标记。"
            "抄写可见字段名与原值；已确认标记身份和位置、仅号码模糊时，抄写可见字段名即可。产品本体用平面图模拟时，"
            "本体面直接显示的序列号属于本体。外盒、旁边松散说明纸上的文字不属于本体。只有检查完整本体范围后确认无标记才用 absent，"
            "并引用检查过的本体页；位置、标记身份或本体不清时用 unknown。"),
    }),
    "R022@3.0": Rule("ecdff595b0643ece01f09f72de2fa467e63190204e132957f74756afe611dd17", decide_r022, {
        "outer_package_number": Field("示例外包装编号", "仅抄写直接印制或粘贴在外包装边界内的材料编号。外包装可核查范围完整且无编号用 absent；独立附签另记。"),
        "fixed_number_tags": record_field({"number_visible": True, "fixed": True},
            "每张独立附签分别记录是否可见材料编号、是否有明确固定件连接到当前包装。无法确认的属性用 null。", {
                "number_visible": maybe_bool, "fixed": maybe_bool,
            }),
        "carrier_scan_complete": Field(True, "完整核对相关外包装和附签载体才填 true。"),
    }, precheck=_precheck_r022),
    "R023@3.0": Rule("76847d4eda6b5c41f884202c66b2044d2b70acde63c913c609ec091e44e75587", decide_r023, {
        "cut_label_fields": record_field(
            {"paired": True, "model_box": [190, 315, 340, 365], "number_box": [190, 398, 480, 455]},
            "同一实际标签实体只写一条记录，不要把两个字段拆成两条记录。独立标签须有实体边界，表格中的两行可以共属同一实体。"
            "paired 表示同一实体同时承载型号和材料编号。四个坐标为原图 0 到 1000 的 [左, 上, 右, 下]，分别紧贴每行的黑色或彩色文字笔画，"
            "不要圈整条背景、整张标签或切线。保留 paired、model_box、number_box 三键。无法定位用 null；无成对字段用 false 和两个 null。", {
                "paired": maybe_bool, "model_box": maybe_image_box, "number_box": maybe_image_box,
            }, measure_boxes=("model_box", "number_box"), text_regions=True),
        "cut_label_scan_complete": Field(True, "任务各相关材料上的标签和字段范围全部查清时填 true。"),
    }),
    "R024@3.0": Rule("a5b299f771f9c19a0e5b76ab7ef0327b315bab2e03c1342278ddf860b4b207fe", decide_r024, {
        "display_center_regions": record_field(
            {"standard": True, "display_box": [130, 170, 865, 830], "mark_box": [430, 375, 530, 495]},
            "逐张定位标准正视图中的实际展示面外边界和练习标志，各框用相对原图 0 至 1000 的 [左, 上, 右, 下]。"
            "展示面是包装面边框，不是原图边框。目标边界、透视或遮挡使测量不可靠用 null。", {
                "standard": maybe_bool, "display_box": maybe_image_box, "mark_box": maybe_image_box,
            }, measure_boxes=("display_box", "mark_box")),
    }),
})
