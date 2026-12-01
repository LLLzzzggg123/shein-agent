"""F10 处理条件触发、择一方案、版本边界和同级冲突。"""

from datetime import date

from ..capabilities import field_availability
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_text, parse_date
from .rule_definition import (
    Field, Rule, declaration, facts_from_roles, maybe_bool, maybe_text, raw_value, record_field,
    recorded_pages, rule_check, text_value,
)


def decide_r060(task, facts):
    """核对型号所在载体，保留依赖未定义尺寸阈值的未知分支。"""
    outer, tag = facts["outer_model"], facts["tag_model"]
    if outer.observed:
        return rule_check(PASS, "外包装上有清楚的型号，两种尺寸分支均允许", outer)
    if outer.status == "absent" and tag.status == "absent":
        return rule_check(FAIL, "外包装与附签均确认没有型号", outer, tag)
    if outer.status == "absent" and tag.observed:
        return rule_check(UNKNOWN, "只有附签上有型号，规则未定义较小尺寸", outer, tag)
    return rule_check(UNKNOWN, "无法确认外包装或附签上是否有型号", outer, tag)


RULES = {
    "R060@3.0": Rule("ef55293ccc4445bd4efc3058b14a19288c8b89a0466d06955aaa9a311ab7c22f", decide_r060, {
        "outer_model": Field("示例包装型号", "先定位外包装物体的真实边界。型号印在其边界内或明显贴在外包装上才抄写。包装旁边的独立标签，即使同一张图且有线连接，也不算在包装边界内。完整外包装看清但无型号用 absent，目标区域被盖用 occluded。"),
        "tag_model": Field("示例附签型号", "只抄写明确位于附签上的型号。包装边界外由线连接的独立标签属于附签。完整实拍可见且没有附签，或附签完整可见而无型号，均用 absent 并引用该页。无法确认载体时用 unknown。"),
    }),
}


def _charging_applicability(task):
    category = text_value(declaration(task, "category"))
    power = text_value(declaration(task, "power_mode"))
    if (category is not None and category != "桌面灯") or (power is not None and power != "可充电"):
        return "not_applicable", "申报明确不属于可充电桌面灯"
    if category is None or power is None:
        return "unknown", "缺少品类或供电方式申报"
    return "applicable", ""


def decide_r055(task, facts):
    """仅检查包装上的目标警示文字。"""
    wording = facts["charging_warning_text"]
    if facts_from_roles(task, wording, "package_photos"):
        value = raw_value(wording)
        if value is not None and "充电前阅读说明" in normalize_text(value):
            return rule_check(PASS, "包装确有规定的充电警示", wording)
        if wording.status == "absent":
            return rule_check(FAIL, "已确认包装缺少规定的充电警示", wording)
        if value is not None and raw_value(facts["package_warning_scan_complete"]) is True:
            return rule_check(FAIL, "完整检查的包装上未见规定的充电警示", wording)
    return rule_check(UNKNOWN, "无法确认包装是否有规定的充电警示", wording)


def _quantity_applicability(task):
    quantity = declaration(task, "declared_quantity")
    if type(quantity) is not int or quantity < 1:
        return "unknown", "申报数量缺失或不是正整数"
    if quantity == 1:
        return "not_applicable", "申报数量为一件"
    return "applicable", ""


def decide_r056(task, facts):
    """多件装必须有标题及确实位于其下的清单条目。"""
    contents, scan = facts["contents_sections"], facts["contents_scan_complete"]
    unresolved = contents.status not in ("observed", "absent")
    for material, row in recorded_pages(task, contents):
        if material["role"] != "package_photos":
            continue
        heading = text_value(row["heading"])
        if heading is None:
            unresolved = True
            continue
        if heading != "内含物":
            continue
        if row["items"]:
            return rule_check(PASS, "包装内含物清单有实际条目", contents)
        unresolved |= row["items"] is None
    if not unresolved and raw_value(scan) is True and facts_from_roles(task, scan, "package_photos"):
        return rule_check(FAIL, "包装检查完整，未见带条目的内含物清单", contents, scan)
    return rule_check(UNKNOWN, "包装的内含物清单或条目无法确认", contents, scan)


def decide_r057(task, facts):
    """各个附签分别核对编号和连接件，两种载体任一合格即可。"""
    package, tags, scan = (facts[k] for k in ("package_number", "number_tags", "number_carrier_scan_complete"))
    package_valid = facts_from_roles(task, package, "package_photos")
    if package_valid and package.observed:
        return rule_check(PASS, "外包装上可见材料编号", package)
    tag_unknown = tags.status not in ("observed", "absent")
    for material, row in recorded_pages(task, tags):
        if material["role"] not in ("package_photos", "product_photos", "tag_photos"):
            tag_unknown = True
            continue
        has_number = text_value(row["number_text"]) is not None
        is_blocked = text_value(row["obstruction"]) is not None
        if has_number and not is_blocked and row["attachment_path"] == "both_ends_visible":
            return rule_check(PASS, "同一固定附签上可见编号和连接", tags)
        tag_unknown |= row["number_absent"] is not True and row["attachment_path"] != "detached"
    if package_valid and package.status == "absent" and not tag_unknown and raw_value(scan) is True:
        return rule_check(FAIL, "外包装无编号且确认没有合格的固定附签方案", package, tags, scan)
    return rule_check(UNKNOWN, "载体或附签连接证据不足", package, tags, scan)


def _production_date(task):
    value = declaration(task, "production_date")
    return parse_date(value) if isinstance(value, str) else None


def _precheck_r058(task):
    if _production_date(task) is None:
        return rule_check(UNKNOWN, "缺少可核对的商品生产日期")
    return None


def decide_r058(task, facts):
    """按生产日选择前缀，保留材料里的大小写及分隔符。"""
    model = facts["production_model_text"]
    produced = _production_date(task)
    if produced is None:
        return _precheck_r058(task)
    expected = "OLD-" if produced < date(2026, 1, 1) else "NEW-"
    status = (field_availability(model) if facts_from_roles(task, model, "package_photos", "product_photos")
              else UNKNOWN)
    if status == PASS:
        status = PASS if normalize_text(model.raw_value).startswith(expected) else FAIL
    return rule_check(status, f"生产日期 {produced} 对应前缀 {expected}", model)


_BLUE_DECLARATIONS = {"蓝色", "蓝盒", "蓝色练习盒"}


def _practice_box_applicability(task):
    explicit = declaration(task, "is_practice_box")
    category = text_value(declaration(task, "category"))
    if explicit is True or (explicit is None and category == "练习盒"):
        return "applicable", ""
    if explicit is False or (explicit is None and category is not None):
        return "not_applicable", "申报商品不属于练习盒"
    return "unknown", "无法根据申报确认是否为练习盒"


def _precheck_r059(task):
    color = text_value(declaration(task, "declared_color_name"))
    if color in _BLUE_DECLARATIONS:
        return rule_check(UNKNOWN, "蓝色练习盒同时须展示且不得展示空心圆；两条同级要求无优先级")
    if color is None:
        return rule_check(UNKNOWN, "缺少申报颜色，无法排除同级条款冲突")
    return None


def decide_r059(task, facts):
    """先保留同级冲突，再检查无该冲突的练习盒。"""
    check = _precheck_r059(task)
    if check is not None:
        return check
    front = facts["front_hollow_circle"]
    if not facts_from_roles(task, front, "package_photos"):
        return rule_check(UNKNOWN, "缺少可核对的包装正面圆标证据", front)
    state = field_availability(front)
    if front.observed and front.raw_value is False:
        state = FAIL
    return rule_check(state, "核对包装正面是否展示空心圆", front)


def _text_items(value):
    return value is None or (isinstance(value, list) and all(text_value(item) for item in value))


RULES.update({
    "R055@3.0": Rule("c3d8a48b2137ba236ef9d059f0fbb2a52f831e4de50cf873adc57b5016895445", decide_r055, {
        "charging_warning_text": Field("请盖紧瓶盖", "只抄写包装上与充电前提示相关的文字原文。完整检查后没有该类提示用 absent。"),
        "package_warning_scan_complete": Field(True, "相关包装文案区域完整清晰才填 true。"),
    }, applicability=_charging_applicability),
    "R056@3.0": Rule("b0e15766687177cfac024aafc864fd328b88ef3f15543f1818550a1a4ffcb880", decide_r056, {
        "contents_sections": record_field({"heading": "内含物", "items": ["示例配件"]},
            "按包装上的标题和对应条目分组，抄写内含物区标题及条目文字。确有标题但完整看清为空时 items=[]，条目被挡用 null。", {
                "heading": maybe_text, "items": _text_items,
            }),
        "contents_scan_complete": Field(True, "包装相关区域全部检查清楚才填 true，并引用已查页。"),
    }, applicability=_quantity_applicability),
    "R057@3.0": Rule("5e79cca0b1ad7104733a822148cf7e323934b79c1a331e1816ff4e2593394954", decide_r057, {
        "package_number": Field("示例材料编号", "只抄写直接在外包装物体边界内印制或粘贴的材料编号。完整包装可见但无编号用 absent，被遮挡用 occluded。独立附签即使连接也另行记录。"),
        "number_tags": record_field({"number_text": "示例编号", "number_absent": False,
                                     "obstruction": "附签孔上方有纸贴", "attachment_path": "occluded"},
            "每个独立附签单独记录。number_text 为附签上的材料编号原值，读不到写 null。number_absent 只在看清附签且确无编号时写 true。"
            "先检查从附签孔到包装的路径，若途中有覆盖块、遮挡物或纸贴（包括材质带纹的块），obstruction 写目视所见，"
            "attachment_path 写 occluded。整段固定件及两端都确实可见才写 both_ends_visible，obstruction 写 null。"
            "仅露挂孔或一截线、包装端不可确认用 unknown；确认附签脱离用 detached。", {
                "number_text": maybe_text, "number_absent": maybe_bool, "obstruction": maybe_text,
                "attachment_path": lambda value: value in ("both_ends_visible", "detached", "occluded", "unknown"),
            }),
        "number_carrier_scan_complete": Field(True, "可确认已核对完整外包装及相关附签、没有其它候选载体时填 true。"),
    }),
    "R058@3.0": Rule("1410ff8170a55f31d0b15e6d375ac3b5446c56387063381aa6c8a9c8d62fc2db", decide_r058, {
        "production_model_text": Field("EXAMPLE-7", "逐字符抄写当前商品标签上的主型号。不改变大小写、连字符，不用申报替代。"),
    }, precheck=_precheck_r058),
    "R059@3.0": Rule("7ff90bc5f2236fe5e6a366aacba456a6d97464338a33423fd7abd99f5c40ec4c", decide_r059, {
        "front_hollow_circle": Field(True, "只查看包装正面，看是否存在实物上的闭合且内部空白的圆标。确认有输出 observed/true，完全看清正面但没有输出 absent/null，遮挡或无正面用 unknown/null。"),
    }, applicability=_practice_box_applicability, precheck=_precheck_r059),
})
