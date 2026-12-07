"""12 条进阶规则的视觉关系变体。

模型判断图中的局部关系并给出材料页和可见依据。申报条件、材料筛选、
跨页合并与最终输出仍由代码执行。构建时显式开启这些变体。
"""

from dataclasses import replace

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model
from .f01_photo_evidence import RULES as F01, _front_candidates, _photo_candidates
from .f02_product_identity import RULES as F02
from .f04_label_placement import RULES as F04
from .f05_visual_relations import RULES as F05
from .f10_rule_applicability import RULES as F10
from .rule_definition import (
    Field, declaration, facts_from_roles, material_context, maybe_bool, maybe_text,
    raw_value, record_field, recorded_pages, rule_check, text_value,
)


def _view_field(example, instructions, *states):
    return record_field({"state": example, "cue": "可见依据"},
                        instructions + " cue 简短说明图上哪部分支持该状态；推断不出用 null。",
                        {"state": lambda value: value in states, "cue": maybe_text})


def _candidates(task, *roles, front=False):
    return {
        m["material_id"] for m in task["materials"]
        if m["role"] in roles
        and (not front or material_context(task, m).get("face_id") in (None, "front"))
    }


def _cited_ids(fact):
    return {source.material_id for source in fact.sources}


def _single_view(task, fact, allowed, positives, negatives, messages, *, accept=None):
    """逐图接受一个满足证据要求的关系，明确全部失败时才判违规。"""
    settled = set()
    for material, row in recorded_pages(task, fact):
        key = material["material_id"]
        if key not in allowed:
            continue
        if row["state"] in positives and (accept is None or accept(material)):
            return rule_check(PASS, messages[0], fact)
        if row["state"] in negatives:
            settled.add(key)
    if fact.status == "absent":
        settled.update(_cited_ids(fact))
    if allowed and allowed <= settled:
        return rule_check(FAIL, messages[1], fact)
    return rule_check(UNKNOWN, messages[2], fact)


def judge_r001(task, facts):
    return _single_view(
        task, facts["main_view_relation"], set(_front_candidates(task)),
        {"all_edges"}, {"cropped", "not_main"},
        ("同一实拍完整显示包装主面的四条边", "候选实拍均未完整显示包装主面四边",
         "仍无法确认主面四边完整或是否为实拍"),
        accept=lambda m: material_context(task, m).get("source_type") == "photo",
    )


def judge_r004(task, facts):
    allowed = set(_photo_candidates(task, "package_photos", "product_photos", "tag_photos"))
    if not allowed:
        return rule_check(FAIL, "未提交含附签、固定件与相连载体的实拍")
    return _single_view(
        task, facts["attachment_relation"], allowed, {"linked"}, {"detached", "no_tag"},
        ("同一原图能追踪连接件连到附签和商品或包装", "已查候选图均缺少实际连接证据",
         "附签与商品或包装的连接仍不可确认"),
    )


def judge_r005(task, facts):
    main, supplements = facts["main_target_visibility"], facts["supplement_relationships"]
    visibility = raw_value(main)
    if visibility == "clear":
        return rule_check(PASS, "主图的目标字段未被遮挡", main)
    if visibility != "occluded":
        return rule_check(UNKNOWN, "无法确认主图目标字段是否被遮挡", main)
    main_ids = _cited_ids(main)
    candidates = {m["material_id"] for m in task["materials"]} - main_ids
    contradicted = set()
    for material, row in recorded_pages(task, supplements):
        key = material["material_id"]
        if key not in candidates:
            continue
        if row["state"] == "same_clear":
            return rule_check(PASS, "可见依据支持同一字段，且补图目标清楚", main, supplements)
        if row["state"] in ("different", "same_occluded", "irrelevant"):
            contradicted.add(key)
    if not candidates or (supplements.observed and candidates <= contradicted):
        return rule_check(FAIL, "主图已遮挡，且没有同一字段的无遮挡补图", main, supplements)
    if supplements.status == "absent" and candidates <= _cited_ids(supplements):
        return rule_check(FAIL, "候选页均已查清，没有同一字段的无遮挡补图", main, supplements)
    return rule_check(UNKNOWN, "候选补图与主图的字段身份或可读性无法确认", main, supplements)


def judge_r011(task, facts):
    links, scan = facts["replacement_pairs"], facts["replacement_scope"]
    old, new = (text_value(declaration(task, name)) for name in ("old_model", "declared_model"))
    if old is None or new is None:
        return rule_check(UNKNOWN, "缺少旧型号或申报新型号", links)
    endpoints = set()
    unresolved = links.status not in ("observed", "absent")
    for m, row in recorded_pages(task, links):
        if m["role"] != "certificate_pages":
            continue
        a, b = (text_value(row[k]) for k in ("from_model", "to_model"))
        if a is None or b is None:
            unresolved = True
        elif normalize_model(a) == normalize_model(old):
            endpoints.add(normalize_model(b))
    if len(endpoints) > 1:
        return rule_check(FAIL, "证明中旧型号明确对应多个目标型号", links)
    if raw_value(scan) is True and not unresolved and facts_from_roles(task, scan, "certificate_pages"):
        if endpoints == {normalize_model(new)}:
            return rule_check(PASS, "证明明确给出旧型号到申报型号的一对一替代", links, scan)
        return rule_check(FAIL, "证明中未查到所需方向和端点的替代关系", links, scan)
    return rule_check(UNKNOWN, "替代关系对应端点或范围无法确认", links, scan)


def judge_r019(task, facts):
    return _single_view(
        task, facts["front_mark_relation"], _candidates(task, "package_photos", front=True),
        {"on_front"}, {"clear_front_no_mark"},
        ("主型号标记位于规定正面", "完整清晰的包装正面无主型号标记", "正面或主型号标记位置无法核对"),
    )


def judge_r020(task, facts):
    placement = facts["serial_carrier_relation"]
    body = _candidates(task, "product_photos")
    allowed = body | _candidates(task, "package_photos")
    result = _single_view(
        task, placement, allowed, {"on_body"}, {"body_clear_no_mark"},
        ("序列号标记直接位于或固定于商品本体", "完整本体检查确认缺少序列号标记",
         "序列号标记与本体的归属尚无法确认"),
    )
    if result.status != UNKNOWN:
        return result
    checked_body = {m["material_id"] for m, row in recorded_pages(task, placement)
                    if row["state"] == "body_clear_no_mark"}
    if body and body <= checked_body:
        return rule_check(FAIL, "所有规定的商品本体页查全且无序列号标记", placement)
    return result


def judge_r021(task, facts):
    return _single_view(
        task, facts["same_label_relation"], _candidates(task, "package_photos", "product_photos", "tag_photos"),
        {"same"}, {"separate", "missing"},
        ("同一可辨标签边界内同时有型号与材料编号", "检查完整的材料确认字段分属不同标签或缺失",
         "无法确认标签边界或两个字段归属"),
    )


def judge_r025(task, facts):
    return _single_view(
        task, facts["round_mark_structure"], _candidates(task, "package_photos"),
        {"valid"}, {"open", "solid", "inner_text", "missing"},
        ("已确认闭合空心圆且内部无字", "已检查相关包装，未找到闭合且无内文的空心圆",
         "圆标结构或内部范围无法确认"),
    )


def judge_r026(task, facts):
    return _single_view(
        task, facts["triangle_mark_structure"], _candidates(task, "package_photos", "product_photos", "tag_photos"),
        {"valid"}, {"unclosed_or_missing", "wrong_count", "outside"},
        ("同一个闭合三角框内恰有一枚实心点", "已查标志存在明确的边框、点数或位置违规",
         "三角框与点的同图结构无法确认"),
    )


def judge_r028(task, facts):
    required = {"蓝版": "blue", "黄版": "yellow"}.get(text_value(declaration(task, "declared_color_version")))
    if required is None:
        return rule_check(UNKNOWN, "版本没有已确认的颜色要求")
    colors = facts["colored_dot_relation"]
    return _single_view(
        task, colors, _candidates(task, "package_photos"), {required, "both"}, {"other", "no_dot", "blue" if required == "yellow" else "yellow"},
        ("规定标识区的可见圆点颜色符合申报版本", "完整可判色的标识区未见要求颜色的圆点",
         "圆点所属标识区、颜色或检查范围不清"),
    )


def judge_r029(task, facts):
    views = facts["valid_star_counts"]
    complete = set()
    allowed = _candidates(task, "package_photos", front=True)
    for material, row in recorded_pages(task, views):
        count = row["confirmed_count"]
        if material["material_id"] not in allowed or count is None:
            continue
        if count > 3:
            return rule_check(FAIL, "同一正面已确认超过三枚有效实心星", views)
        if row["front_complete"] is True:
            complete.add(count)
    if len(complete) == 1:
        count = complete.pop()
        return rule_check(PASS if count == 3 else FAIL, f"完整正面可确认 {count} 枚未作废实心星", views)
    return rule_check(UNKNOWN, "正面或有效星的数量无法确认", views)


def judge_r057(task, facts):
    package, tags, scan = (facts[name] for name in ("package_number", "tag_number_relation", "number_carrier_scan_complete"))
    package_valid = facts_from_roles(task, package, "package_photos")
    if package_valid and package.observed:
        return rule_check(PASS, "外包装已有可见材料编号", package)
    unresolved = tags.status not in ("observed", "absent")
    for material, row in recorded_pages(task, tags):
        if material["role"] not in ("package_photos", "product_photos", "tag_photos"):
            unresolved = True
            continue
        if row["state"] == "linked_with_number":
            return rule_check(PASS, "同一附签有可见编号且固定件两端可追踪", tags)
        unresolved |= row["state"] == "unclear"
    if package_valid and package.status == "absent" and raw_value(scan) is True and not unresolved:
        return rule_check(FAIL, "两种允许的编号载体均明确不满足要求", package, tags, scan)
    return rule_check(UNKNOWN, "外包装或附签的编号与连接关系无法核完", package, tags, scan)


def _variant(family, rule_id, decide, **fields):
    rule_key = f"{rule_id}@3.0"
    return rule_key, replace(family[rule_key], decide=decide, fields=fields)


VISUAL_RULES = dict((
    _variant(F01, "R001", judge_r001, main_view_relation=_view_field(
        "all_edges", "逐张判断包装真正主面的外边界。all_edges 四边全可见；cropped 边被画幅截掉；"
        "occluded 有物遮住边；not_main 无主面；unclear 无法确定。内部遮住文字保持四边原判。",
        "all_edges", "cropped", "occluded", "not_main", "unclear")),
    _variant(F01, "R004", judge_r004, attachment_relation=_view_field(
        "linked", "逐张看附签、固定件与当前商品或包装是否形成同画面可追踪的真实连接。"
        "linked 能追踪固定件的两端；detached 明确只见脱离或明确未连的附签；no_tag 清楚没有目标附签；unclear 遮挡、裁切或有疑义。",
        "linked", "detached", "no_tag", "unclear")),
    _variant(F01, "R005", judge_r005,
             main_target_visibility=Field("occluded", "定位指定主视图与目标字段。引用实际主图页。目标确认无遮挡用 clear；"
                                          "明确被覆盖物挡住用 occluded；主图或目标不明用 unknown。",
                                          lambda value: value in ("clear", "occluded")),
             supplement_relationships=_view_field(
                 "same_clear", "结合主图与候选补图，逐候选图判断目标字段关系。same_clear 表示有充分可见业务锚点能确认同一标签同一字段且目标无遮挡；"
                 "same_occluded 表示同一目标但仍挡住；different 表示明确属于别的标签或字段；irrelevant 为明确无关；unclear 为无法确认。"
                 "同一个可重复产品型号、相同颜色或相似排版本身不足以确认同一标签。每条记录引用候选补图页。",
                 "same_clear", "same_occluded", "different", "irrelevant", "unclear")),
    _variant(F02, "R011", judge_r011,
             replacement_pairs=record_field({"from_model": "旧型号原文", "to_model": "新型号原文", "quote": "证明所写的方向"},
                 "只从证明中逐项识别明确的替代关系。阅读句子、方向箭头或行列标题，保留旧到新的指向。"
                 "仅并列展示的型号不建立配对。明确关系但一端被挡用 null。quote 抄关系证据或描述明确方向。",
                 {"from_model": maybe_text, "to_model": maybe_text, "quote": maybe_text}),
             replacement_scope=Field(True, "已检查完整证明的所有可能载有替代关系的区域才填 true。并列清单清楚且无其他相关区域可以确认完整。")),
    _variant(F04, "R019", judge_r019, front_mark_relation=_view_field(
        "on_front", "逐张辨认指定包装正面与主型号标记。on_front 是指定正面有主型号标记；"
        "clear_front_no_mark 是完整清楚的指定正面没有标记；not_front 为背面或侧面，unclear 为证据不足。无需号码可读。",
        "on_front", "clear_front_no_mark", "not_front", "unclear")),
    _variant(F04, "R020", judge_r020, serial_carrier_relation=_view_field(
        "on_body", "逐张观察序列号标记与商品本体的实际归属。on_body 直接印制或固定在本体；body_clear_no_mark 清晰完整本体无标记；"
        "outside_body 只观察到外包装或可取下的说明纸；unclear 位置或覆盖不足。角色 product_photos 是模拟本体，号码值可模糊但标记身份须明确。",
        "on_body", "body_clear_no_mark", "outside_body", "unclear")),
    _variant(F04, "R021", judge_r021, same_label_relation=_view_field(
        "same", "在同一原图检查两个字段是否在同一个实体标签边框内。same 两者同框在一个实体；separate 分属清楚可辨的两个标签；"
        "missing 是范围完全查清才确认至少一字段缺失；unclear 是标签边界或字段归属不明。两个相邻字段或同一张图本身不证明同标签。",
        "same", "separate", "missing", "unclear")),
    _variant(F05, "R025", judge_r025, round_mark_structure=_view_field(
        "valid", "在同一圆标实例观察形状。valid 为闭合空心且内部无字；open 为明显缺口；solid 为实心；inner_text 为内部确有文字；"
        "missing 为完整标志区无圆标；unclear 为遮挡或无法确认。遮挡不能充当真实开口。",
        "valid", "open", "solid", "inner_text", "missing", "unclear")),
    _variant(F05, "R026", judge_r026, triangle_mark_structure=_view_field(
        "valid", "只观察目标三角点标本身。valid 为确有闭合三角边框且只一枚实心点并且在框内；"
        "unclosed_or_missing 为无闭合边框；wrong_count 为点数明确不是一；outside 为唯一点在框外；unclear 为证据不清。查看标志附近的框外点。",
        "valid", "unclosed_or_missing", "wrong_count", "outside", "unclear")),
    _variant(F05, "R028", judge_r028, colored_dot_relation=_view_field(
        "blue", "在可辨颜色的包装标识区判读圆点与颜色归属。blue 仅见要求的两种颜色中的蓝点；yellow 仅见黄点；both 两类均有；"
        "other 是完整看清只见其他颜色；no_dot 是完整看清无圆点；unclear 包括灰度、遮挡和区域不清。blue/yellow 的排他状态须查清整个标识区。",
        "blue", "yellow", "both", "other", "no_dot", "unclear")),
    _variant(F05, "R029", judge_r029, valid_star_counts=record_field(
        {"confirmed_count": 3, "front_complete": True, "cue": "可见依据"},
        "逐张看包装指定正面，辨认每枚星的实心和作废标记是否属于该星。返回已确认未作废实心星的数量。"
        "front_complete 仅在正面完整且可排除其他候选星时为 true。无法确认数量用 null。cue 描述星所在区域和可见作废标记。",
        {"confirmed_count": lambda value: value is None or type(value) is int and value >= 0,
         "front_complete": maybe_bool, "cue": maybe_text})),
    _variant(F10, "R057", judge_r057, package_number=F10["R057@3.0"].fields["package_number"],
             tag_number_relation=_view_field(
                 "linked_with_number", "逐一观察独立附签，判断同一附签上是否有可见材料编号，并能追踪实际固定件的全路两端。"
                 "linked_with_number 要同时看清编号及包装端、附签端。cue 写看到的两端。"
                 "detached_or_no_number 仅用于确认不连或完整检查没有编号。遮挡块挡住任何端点或路径、仅见一截线或只见孔用 unclear。",
                 "linked_with_number", "detached_or_no_number", "unclear"),
             number_carrier_scan_complete=F10["R057@3.0"].fields["number_carrier_scan_complete"]),
))
