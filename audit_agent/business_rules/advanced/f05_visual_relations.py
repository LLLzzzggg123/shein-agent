"""F05 核验图标外形、位置、颜色、数量与尺寸比。"""

from ..capabilities import maybe_image_box
from ..checks import FAIL, PASS, UNKNOWN
from .rule_definition import (
    Field, Rule, declaration, facts_from_roles, material_context, maybe_bool,
    raw_value, record_field, recorded_pages, rule_check, text_value,
)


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


def _declared_circle_applicability(task):
    mark = text_value(declaration(task, "declared_mark_type"))
    if mark is None:
        return "unknown", "缺少标志类型申报"
    if mark != "圆标":
        return "not_applicable", "申报未使用圆标"
    return "applicable", ""


def decide_r025(task, facts):
    """圆标应闭合、空心，且内部无文字。"""
    outline, inner = facts["circle_outline"], facts["circle_inner_text"]
    outline_value = raw_value(outline) if facts_from_roles(task, outline, "package_photos") else None
    inner_value = raw_value(inner) if facts_from_roles(task, inner, "package_photos") else None
    if outline_value in ("solid", "open") or inner_value is True:
        return rule_check(FAIL, "已确认圆标实心、开口或内部有文字", outline, inner)
    if outline.status == "absent" and facts_from_roles(task, outline, "package_photos"):
        return rule_check(FAIL, "规定区域清楚可核对但没有圆标", outline)
    if outline_value == "closed_hollow" and inner_value is False:
        shared = {(s.material_id, s.page_index) for s in outline.sources} & {
            (s.material_id, s.page_index) for s in inner.sources
        }
        if shared:
            return rule_check(PASS, "同页目标圆标为闭合空心圆且无内部文字", outline, inner)
    return rule_check(UNKNOWN, "圆标闭合、填充或内部文字状态无法核实", outline, inner)


def _eligible_front(task, material, row):
    context = material_context(task, material)
    return (material["role"] == "package_photos" and context.get("face_id") in (None, "front")
            and (context.get("face_id") == "front" or row["front"] is True))


def decide_r027(task, facts):
    """两个标志须同视图，圆标中心横坐标严格小于方标。"""
    positions = facts["paired_symbol_boxes"]
    outcomes = set()
    for material, row in recorded_pages(task, positions):
        if not _eligible_front(task, material, row):
            continue
        circle, square = row["circle_box"], row["square_box"]
        if circle and square:
            outcomes.add(circle[0] + circle[2] < square[0] + square[2])
        elif row["both_present"] is False:
            outcomes.add(False)
    if len(outcomes) == 1:
        return rule_check(PASS if outcomes.pop() else FAIL, "核对同图圆标与方标及其横向次序", positions)
    return rule_check(UNKNOWN, "指定正面两种标志或其横向位置无法确定", positions)


_DECLARED_DOT_COLOR = {"蓝版": "蓝色", "黄版": "黄色"}


def _color_applicability(task):
    version = text_value(declaration(task, "declared_color_version"))
    if version in _DECLARED_DOT_COLOR:
        return "applicable", ""
    if version is None:
        return "unknown", "未知包装申报版本"
    return "not_applicable", "申报版本未触发蓝版或黄版圆点要求"


def _precheck_r028(task):
    if text_value(declaration(task, "image_color_mode")) in ("grayscale", "黑白", "灰度"):
        modes = [material_context(task, m).get("image_color_mode") for m in task["materials"]]
        if not any(mode in ("color", "彩色") for mode in modes):
            return rule_check(UNKNOWN, "已声明黑白材料，无法区分圆点颜色")


def decide_r028(task, facts):
    """从指定标识区寻找对应申报颜色的圆点。"""
    dots = facts["color_dot_views"]
    target = _DECLARED_DOT_COLOR.get(text_value(declaration(task, "declared_color_version")))
    if target is None:
        return rule_check(UNKNOWN, "申报版本无法映射到要求颜色", dots)
    complete = False
    for material, row in recorded_pages(task, dots):
        if material["role"] != "package_photos" or row["color_visible"] is not True:
            continue
        if target in {text_value(color) for color in row["colors"]}:
            return rule_check(PASS, "标识区存在申报版本规定颜色的圆点", dots)
        complete |= row["complete"] is True
    return rule_check(FAIL if complete else UNKNOWN, "核对标识区是否有申报版本要求颜色的圆点", dots)


def _star_states(value):
    return isinstance(value, list) and all(
        isinstance(item, dict) and set(item) == {"solid", "voided"}
        and all(maybe_bool(state) for state in item.values()) for item in value
    )


def decide_r029(task, facts):
    """每个包装正面独立统计可确认的有效实心星。"""
    views = facts["front_star_views"]
    exact_counts = set()
    for material, row in recorded_pages(task, views):
        if not _eligible_front(task, material, row):
            continue
        count = sum(mark["solid"] is True and mark["voided"] is False for mark in row["stars"])
        if count > 3:
            return rule_check(FAIL, f"正面已确认 {count} 枚有效实心星，超过三枚", views)
        unresolved = any(mark["solid"] is not False and mark["voided"] is not True
                         and None in mark.values() for mark in row["stars"])
        if row["complete"] is True and not unresolved:
            exact_counts.add(count)
    if len(exact_counts) == 1:
        count = exact_counts.pop()
        return rule_check(PASS if count == 3 else FAIL, f"完整正面有 {count} 枚未作废实心星", views)
    return rule_check(UNKNOWN, "正面覆盖或标志状态不足以确定有效星形数量", views)


def decide_r030(task, facts):
    """同视图同组内在统一尺度比较标志与字高。"""
    views = facts["mark_height_regions"]
    outcomes = set()
    for material, row in recorded_pages(task, views):
        context = material_context(task, material)
        if (material["role"] != "package_photos" or context.get("face_id") not in (None, "front")
                or context.get("is_standard_front_view") is False or row["standard"] is not True):
            continue
        mark, text = row["mark_box"], row["text_box"]
        if mark is not None and text is not None:
            mark_height = mark[3] - mark[1]
            glyph_height = text[3] - text[1]
            outcomes.add(2 * mark_height >= 3 * glyph_height)
    if len(outcomes) == 1:
        return rule_check(PASS if outcomes.pop() else FAIL, "在同一标准正视图比较标志高度与 1.5 倍同组字符高度", views)
    return rule_check(UNKNOWN, "透视、遮挡或区域测量不足以核对相对高度", views)


def _maybe_colors(value):
    return isinstance(value, list) and all(text_value(color) for color in value)


RULES.update({
    "R025@3.0": Rule("1bcb9bf289788923816b51cc7d201a14cf0a1ee92013079d5b7781e0fd4076e0", decide_r025, {
        "circle_outline": Field("closed_hollow", "只看包装上可见的目标圆标。raw_value 用 closed_hollow（闭合空心）、solid（实心）、open（明确有开口）。遮挡导致边缘未知用 occluded。完整查清无圆标用 absent。",
                                lambda value: value in ("closed_hollow", "solid", "open")),
        "circle_inner_text": Field(False, "对同一个圆标，内部可见文字写 true；内部完整清楚且没有文字写 false；不可判断用 unknown。"),
    }, applicability=_declared_circle_applicability),
    "R027@3.0": Rule("210c00fd57f13ca99f5ff1cc682c5e0e942d0647e86022008679326fe7be2ad9", decide_r027, {
        "paired_symbol_boxes": record_field(
            {"front": True, "both_present": True, "circle_box": [270, 300, 365, 425], "square_box": [570, 305, 665, 430]},
            "逐张定位指定包装正视图里的圆标与方标。box 为原图 0 至 1000 的 [左, 上, 右, 下]。"
            "多个候选无法对应或位置看不清用 null。both_present=false 仅用于完整正面确定缺一种标志。", {
                "front": maybe_bool, "both_present": maybe_bool,
                "circle_box": maybe_image_box, "square_box": maybe_image_box,
            }, measure_boxes=("circle_box", "square_box")),
    }),
    "R028@3.0": Rule("caa4c1d6221960fe3c1a5adb747de0285c9687cd5601abc2dce5a5e7f131c2de", decide_r028, {
        "color_dot_views": record_field({"colors": ["黄色"], "color_visible": True, "complete": True},
            "逐张观察其标识区的圆点，抄写可辨颜色例如“蓝色”“黄色”。黑白或颜色不可辨时 color_visible=false。"
            "complete 表示指定标识区看清，确实没有可见圆点用空数组。", {
                "colors": _maybe_colors, "color_visible": maybe_bool, "complete": maybe_bool,
            }),
    }, applicability=_color_applicability, precheck=_precheck_r028),
    "R029@3.0": Rule("7de9a28d03df67e241f66c4d1188545faedd81e633de8d06b2cdbfd633e4b8dc", decide_r029, {
        "front_star_views": record_field(
            {"front": True, "complete": True, "stars": [{"solid": True, "voided": False}]},
            "每张包装正面单独记录。逐枚星形记录 solid（是否实心）和 voided（该枚是否有作废记号），"
            "有疑问用 null，仍保留该枚。完整看清主面才将 complete 填 true。", {
                "front": maybe_bool, "complete": maybe_bool, "stars": _star_states,
            }),
    }),
    "R030@3.0": Rule("da1eaad199e1f955a6565b3988f17ed622f46f346f08e566a3c3c5718ce924b7", decide_r030, {
        "mark_height_regions": record_field(
            {"standard": True, "mark_box": [650, 470, 705, 545], "text_box": [380, 470, 535, 525]},
            "在标准正视图定位同组的练习标志和型号字符。练习标志可以只是无文字的实心几何形状。"
            "text_box 紧贴实际型号值的字符，排除“型号”字段名或其它文字。"
            "每个框用原图 0 至 1000 的 [左, 上, 右, 下]，给实际框而不估算比例。"
            "透视或遮挡影响测量时相应框填 null。", {
                "standard": maybe_bool, "mark_box": maybe_image_box, "text_box": maybe_image_box,
            }, measure_boxes=("mark_box", "text_box")),
    }),
})
