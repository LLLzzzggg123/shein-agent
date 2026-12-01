"""F01 核验实拍覆盖、页码、附签、补图及材料角色。"""

from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model, normalize_text
from .rule_definition import (
    Field, Rule, declaration, material_context, maybe_bool, maybe_text, nonempty_strings,
    raw_value, record_field, recorded_pages, rule_check, source_fact, text_value,
)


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


def _boolean_applicability(task, key, description):
    value = declaration(task, key)
    if value is True:
        return "applicable", ""
    if value is False:
        return "not_applicable", f"申报明确无{description}"
    return "unknown", f"申报缺少{description}条件"


def _outer_package_applicability(task):
    return _boolean_applicability(task, "has_outer_package", "外包装")


def _tag_applicability(task):
    return _boolean_applicability(task, "uses_tag", "附签使用")


def _photo_candidates(task, *roles):
    return {m["material_id"]: m for m in task["materials"]
            if m["role"] in roles and material_context(task, m).get("source_type") not in ("design", "render")}


def _front_candidates(task):
    return {key: m for key, m in _photo_candidates(task, "package_photos").items()
            if material_context(task, m).get("face_id") in (None, "front")}


def _precheck_r001(task):
    if not _front_candidates(task):
        return rule_check(FAIL, "清单中未提交包装主视图实拍")


def decide_r001(task, facts):
    """每张主视图独立检查，四边须同时完整。"""
    views = facts["package_main_views"]
    candidates = _front_candidates(task)
    failed = set()
    for material, row in recorded_pages(task, views):
        key = material["material_id"]
        if key not in candidates:
            continue
        context = material_context(task, material)
        if row["main"] is False:
            failed.add(key)
        if row["main"] is not True:
            continue
        edges = row["edges"]
        if "cropped" in edges:
            failed.add(key)
        if all(edge == "visible" for edge in edges) and context.get("source_type") == "photo":
            return rule_check(PASS, "同一张主视图实拍完整显示主面四边", views)
    if set(candidates) <= failed:
        return rule_check(FAIL, "未提交主视图实拍或候选主视图都明确裁去了边界", views)
    return rule_check(UNKNOWN, "主面边界、视图身份或实拍来源尚无法核全", views)


def decide_r002(task, facts):
    """累积已确认的实拍检查面，并保留无法辨认的候选面。"""
    faces = declaration(task, "required_faces")
    views = facts["package_face_views"]
    if not isinstance(faces, list) or not nonempty_strings(faces):
        return rule_check(UNKNOWN, "缺少可核对的 required_faces 申报", views)
    needed = {normalize_text(face) for face in faces}
    candidates = _photo_candidates(task, "package_photos")
    covered, inspected = set(), set()
    for material, row in recorded_pages(task, views):
        key = material["material_id"]
        if key not in candidates or material_context(task, material).get("source_type") != "photo":
            continue
        covered.update(normalize_text(face) for face in row["faces"])
        if row["complete"] is True:
            inspected.add(key)
    if needed <= covered:
        return rule_check(PASS, "申报检查面均有实拍覆盖", views)
    if set(candidates) <= inspected:
        return rule_check(FAIL, "实拍缺申报检查面 " + "、".join(sorted(needed - covered)), views)
    return rule_check(UNKNOWN, "仍有候选实拍无法确认检查面覆盖", views)


def _positive_int(value):
    return type(value) is int and value >= 1


def _precheck_r003(task):
    count = declaration(task, "expected_page_count")
    if not _positive_int(count):
        return rule_check(UNKNOWN, "证明申报总页数不能核对")
    if not any(m["role"] == "certificate_pages" for m in task["materials"]):
        return rule_check(FAIL, "清单中未提交指定证明文件页")


def decide_r003(task, facts):
    """使用图内印刷页号核对页覆盖，源页号仅用于引用。"""
    count = declaration(task, "expected_page_count")
    pages = facts["printed_certificate_pages"]
    if not _positive_int(count):
        return rule_check(UNKNOWN, "证明申报总页数不能核对", pages)
    required = {m["material_id"] for m in task["materials"] if m["role"] == "certificate_pages"}
    inspected, printed = set(), set()
    unreadable = False
    for material, row in recorded_pages(task, pages):
        if material["material_id"] not in required:
            continue
        inspected.add(material["material_id"])
        number = row["printed_page"]
        if number is None:
            unreadable = True
            continue
        if not 1 <= number <= count:
            return rule_check(FAIL, f"印刷页码 {number} 超出 1 至 {count}", pages)
        printed.add(number)
    if not unreadable and required <= inspected:
        if len(printed) == count:
            return rule_check(PASS, f"证明印刷页码完整覆盖 1 至 {count}", pages)
        return rule_check(FAIL, f"证明应有 {count} 页，只确认覆盖 {len(printed)} 个不同页码", pages)
    return rule_check(UNKNOWN, "有证明页的印刷页码不可读或未检查", pages)


def decide_r004(task, facts):
    """附签、连接件和关联载体须同图可见。"""
    views = facts["tag_attachment_views"]
    candidates = _photo_candidates(task, "package_photos", "product_photos", "tag_photos")
    if views.status == "absent" and set(candidates) <= {source.material_id for source in views.sources}:
        return rule_check(FAIL, "已检查的材料均未显示附签及其相连载体", views)
    ruled_out = set()
    for material, row in recorded_pages(task, views):
        key = material["material_id"]
        if key not in candidates:
            continue
        states = (row["tag_visible"], row["connector_visible"], row["carrier_visible"], row["connected"])
        if all(state is True for state in states):
            return rule_check(PASS, "同一视图同时显示附签、连接件及相连载体", views)
        if row["tag_visible"] is False or row["detached"] is True or row["connected"] is False:
            ruled_out.add(key)
    if set(candidates) <= ruled_out:
        return rule_check(FAIL, "未提交满足三要素的连接照片，候选图中未见附着关系", views)
    return rule_check(UNKNOWN, "附签连接或相连载体尚无法核实", views)


def _precheck_r006(task):
    candidates = [m for m in task["materials"] if m["role"] in ("package_photos", "product_photos", "tag_photos")]
    kinds = {text_value(material_context(task, m).get("source_type")) for m in candidates}
    if kinds and kinds <= {"design", "render"}:
        support = [source_fact(m, "材料申报来源", material_context(task, m)["source_type"]) for m in candidates]
        return rule_check(FAIL, "候选材料均标为设计稿或渲染图", *support)
    if kinds and "photo" not in kinds:
        return rule_check(UNKNOWN, "无法确认存在可用的实拍来源")


def decide_r006(task, facts):
    """将每个目标字段绑回其声明的模拟拍摄来源。"""
    entries, scan = facts["variable_identifier_rows"], facts["variable_photo_scan_complete"]
    target = text_value(declaration(task, "target_field"))
    checked = _precheck_r006(task)
    if checked is not None:
        return checked
    eligible = _photo_candidates(task, "package_photos", "product_photos", "tag_photos")
    unknown_target = False
    for material, row in recorded_pages(task, entries):
        if material["material_id"] not in eligible or (target and text_value(row["field"]) != target):
            continue
        source = material_context(task, material).get("source_type")
        if source == "photo" and text_value(row["value"]) is not None:
            return rule_check(PASS, "实际可读的业务编号来自实拍", entries)
        unknown_target = True
    if (raw_value(scan) is True and not unknown_target and eligible
            and all(material_context(task, m).get("source_type") == "photo" for m in eligible.values())
            and entries.status in ("observed", "absent")):
        return rule_check(FAIL, "完整检查的实拍未给出规定业务编号", entries, scan)
    return rule_check(UNKNOWN, "业务编号、实拍来源或实拍检查范围无法确认", entries, scan)


def _edge_states(value):
    return (isinstance(value, list) and len(value) == 4
            and all(edge in ("visible", "cropped", "occluded", "unknown") for edge in value))


RULES.update({
    "R001@3.0": Rule("b0ccc1845c17d0fe31d1a32473274c1c96c96c4be919a784eac90b610496c6b9", decide_r001, {
        "package_main_views": record_field({"main": True, "edges": ["visible", "cropped", "visible", "visible"]},
            "逐张记录包装候选图。main 表示图中确有包装主面。edges 固定按上右下左记录，"
            "visible=该边完整看见，cropped=被画面截断，occluded=有物体挡边，unknown=边无法确认。"
            "边框内部文字被遮不影响主面的四边。图中没有主面时 main=false。", {
                "main": maybe_bool, "edges": _edge_states,
            }),
    }, applicability=_outer_package_applicability, precheck=_precheck_r001),
    "R002@3.0": Rule("d8982265ca5594eebbad71ba9af3e598e4585d75a9c8d0b75c3377aec9811661", decide_r002, {
        "package_face_views": record_field({"faces": ["front"], "complete": True},
            "逐张记录实物包装检查面，faces 用任务材料上下文里的面标识如 front/back，并补充同图能明确辨认的其它面。"
            "有任一候选面无法辨认时 complete=false；完整看清该图的所有面才用 true。不审核各面的文字。", {
                "faces": lambda value: isinstance(value, list) and nonempty_strings(value), "complete": maybe_bool,
            }),
    }),
    "R003@3.0": Rule("9eb5b1f5024d9f3474c54d88e4daff86f0d834200dca0033eb8601fecd09c13a", decide_r003, {
        "printed_certificate_pages": record_field({"printed_page": 2},
            "逐张查看证明页面，在 printed_page 写图内印刷的当前页码数字，比如“第 2 页 / 共 4 页”写整数 2。"
            "页码看不清、缺印刷页号时写 null 并保留记录。材料索引、源页定位及提交顺序均不能当印刷页码。", {
                "printed_page": lambda value: value is None or type(value) is int,
            }),
    }, precheck=_precheck_r003),
    "R004@3.0": Rule("e77e3cb6cc89200132e933f99113d5667ce6413c6ea140aa87fba9cb85e41322", decide_r004, {
        "tag_attachment_views": record_field(
            {"tag_visible": True, "connector_visible": True, "carrier_visible": True, "connected": True, "detached": False},
            "逐张查看有无附签、连接件、相连商品或包装。connected 只有同一实际画面能追踪连接件两端才填 true；"
            "明确不连接填 false，遮挡无法确认填 null。detached 表示明确只拍到独立、脱离载体的附签。", {
                name: maybe_bool for name in ("tag_visible", "connector_visible", "carrier_visible", "connected", "detached")
            }),
    }, applicability=_tag_applicability),
    "R006@3.0": Rule("102a7a4234a45a6d5913c64b07ec76eae85ff297c88fe32cd369450f18840ad1", decide_r006, {
        "variable_identifier_rows": record_field({"field": "批次号", "value": "00042"},
            "逐页抄写实际可见的批次号或序列号；field 只填批次号或序列号，号码被遮挡或不可读用 null。"
            "区分档案号、运输记录及批次备注。每个值必须引用实际抄出的同一材料页。", {
                "field": lambda value: value in ("批次号", "序列号"), "value": maybe_text,
            }),
        "variable_photo_scan_complete": Field(True, "已经完整检查所有候选实拍的规定编号区域时填 true。"),
    }, precheck=_precheck_r006),
})
