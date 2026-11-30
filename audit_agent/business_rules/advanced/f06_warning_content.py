"""F06 警示与说明内容。R031–R036 校验固定文案、限制语、步骤和否定词。"""

import re

from ..capabilities import field_availability
from ..checks import FAIL, NOT_APPLICABLE, PASS, UNKNOWN
from ..comparisons import normalize_text
from .rule_definition import Field, Rule, nonempty_strings, rule_check


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def _joined(lines):
    return "".join(re.sub(r"\s+", "", normalize_text(line)) for line in lines)


def decide_r031(task, facts):
    """包装须完整出现“仅供练习使用”。"""
    wording, scan = facts["warning_text"], facts["warning_scan_complete"]
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "警示文字检查范围不完整", wording, scan)
    if wording.status == "absent" or (wording.observed and "仅供练习使用" not in _joined(wording.raw_value)):
        return rule_check(FAIL, "完整检查范围未见“仅供练习使用”", wording, scan)
    if not wording.observed:
        return rule_check(UNKNOWN, "警示文字无法确认", wording, scan)
    return rule_check(PASS, "完整出现“仅供练习使用”", wording)


def decide_r032(task, facts):
    """出现室内限制语时不得同时出现室外长期放置文案。"""
    indoor, outdoor, scan = (facts[name] for name in
                             ("indoor_claim", "outdoor_claim", "claim_scan_complete"))
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "限制性文案检查范围不完整", indoor, outdoor, scan)
    if indoor.status == "absent" or (indoor.observed and indoor.raw_value is False):
        return rule_check(NOT_APPLICABLE, "包装未出现“仅供室内使用”", indoor, outdoor)
    if not indoor.observed or indoor.raw_value is not True:
        return rule_check(UNKNOWN, "室内限制语无法确认", indoor)
    if outdoor.observed:
        if outdoor.raw_value:
            return rule_check(FAIL, "同时出现室内限制语和室外长期放置文案", indoor, outdoor)
        return rule_check(PASS, "室内限制语没有配套的室外长期放置文案", indoor, outdoor)
    if outdoor.status == "absent":
        return rule_check(PASS, "室内限制语没有配套的室外长期放置文案", indoor, outdoor)
    return rule_check(UNKNOWN, "室外文案无法确认", outdoor)


def decide_r033(task, facts):
    """组装步骤须完整、无重复并按 1、2、3 顺序出现。"""
    steps, scan = facts["assembly_steps"], facts["assembly_scan_complete"]
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "组装说明检查范围不完整", steps, scan)
    if steps.status == "absent":
        return rule_check(FAIL, "完整范围没有组装步骤", steps, scan)
    if not steps.observed:
        return rule_check(UNKNOWN, "组装步骤无法确认", steps)
    normalized = [" ".join(normalize_text(step).split()) for step in steps.raw_value]
    expected = ("1 连接底座", "2 固定主体", "3 检查连接")
    positions = []
    for step in expected:
        if normalized.count(step) != 1:
            return rule_check(FAIL, f"缺少或重复步骤“{step}”", steps)
        positions.append(normalized.index(step))
    if positions != sorted(positions):
        return rule_check(FAIL, "组装步骤次序颠倒", steps)
    return rule_check(PASS, "组装步骤完整且按 1、2、3 排列", steps)


def _applicability_r034(task):
    scenario = task["metadata"].get("scenario")
    if not isinstance(scenario, dict) or "can_disassemble_in_storage" not in scenario:
        return "unknown", "缺少 scenario.can_disassemble_in_storage"
    value = scenario["can_disassemble_in_storage"]
    if not isinstance(value, bool):
        return "unknown", "scenario.can_disassemble_in_storage 不是布尔值"
    if not value:
        return "not_applicable", "商品未申报可在收纳状态拆卸"
    return "applicable", ""


def decide_r034(task, facts):
    """可收纳拆卸商品须同时给出使用和收纳两种拆卸说明。"""
    wording, scan = facts["instruction_text"], facts["instruction_scan_complete"]
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "说明文字检查范围不完整", wording, scan)
    if wording.status == "absent":
        return rule_check(FAIL, "完整范围没有拆卸说明", wording, scan)
    if not wording.observed:
        return rule_check(UNKNOWN, "拆卸说明无法确认", wording)
    text = _joined(wording.raw_value)
    required = ("使用时不可拆卸", "收纳时可拆卸")
    if all(phrase in text for phrase in required):
        return rule_check(PASS, "同时给出使用和收纳两种拆卸条件", wording)
    return rule_check(FAIL, "缺少使用或收纳拆卸条件，或两条件互换", wording)


def decide_r036(task, facts):
    """需要“请勿倒置”的包装不能只显示“倒置”或“请倒置”。"""
    wording, scan = facts["upright_text"], facts["upright_scan_complete"]
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "倒置文案检查范围不完整", wording, scan)
    if wording.status == "absent":
        return rule_check(FAIL, "完整范围没有“请勿倒置”", wording, scan)
    if not wording.observed:
        return rule_check(UNKNOWN, "倒置文案无法确认", wording)
    text = _joined(wording.raw_value)
    if "请勿倒置" in text:
        return rule_check(PASS, "完整保留“请勿倒置”的否定词", wording)
    return rule_check(FAIL, "缺少否定词或只显示“倒置”", wording)


def decide_r035(task, facts):
    """按申报语言匹配官方文案，并用检查范围区分缺句和未知。"""
    wording, scan = facts["wording"], facts["wording_scan_complete"]
    required = {"中文": ("保持干燥",), "英文": ("Keep dry",), "双语": ("保持干燥", "Keep dry")}
    language = task["metadata"].get("language_mode")
    if not isinstance(language, str) or normalize_text(language) not in required:
        return rule_check(UNKNOWN, "任务没有明确的中、英或双语申报", wording, scan)
    text = "\n".join(normalize_text(line) for line in (wording.raw_value or ()))
    found = {"保持干燥": "保持干燥" in text, "Keep dry": bool(re.search(r"(?<!\w)Keep dry(?!\w)", text))}
    missing = [phrase for phrase in required[normalize_text(language)] if not found[phrase]]
    if not missing:
        return rule_check(PASS, "可见文字符合申报语言的精确文案", wording)
    message = "、".join(missing)
    if scan.observed and scan.raw_value is True and (wording.observed or wording.status == "absent"):
        return rule_check(FAIL, f"完整可见的文案缺少 {message}", wording, scan)
    return rule_check(UNKNOWN, f"检查范围不足以确认是否有 {message}", wording, scan)


RULES = {
    "R031@3.0": Rule("bdde9f5d8d67acdffdf6326176556694dc0085923ce5e04c3f447e16d46cdc1a", decide_r031, {
        "warning_text": Field(
            ["仅供练习使用"],
            "逐行抄录包装上可能组成“仅供练习使用”的可见文字，保留换行和原字；"
            "完整范围没有该文案用 absent，遮挡或不可读用 unknown。",
            nonempty_strings),
        "warning_scan_complete": Field(True, "所有可能印有警示文案的区域都完整可辨才填 true。"),
    }),
    "R032@3.0": Rule("2a9b5e9bd8348ad1cfd15fec0332f69814426c64ef15d08b93e64a8dd4fdfd03", decide_r032, {
        "indoor_claim": Field(True, "包装是否出现“仅供室内使用”文案；完整范围没有用 false 或 absent，遮挡/不可读用 unknown。"),
        "outdoor_claim": Field(False, "包装是否出现“适合室外长期放置”文案；完整范围没有用 false 或 absent，遮挡/不可读用 unknown。"),
        "claim_scan_complete": Field(True, "两类限制性文案的检查范围都完整可辨才填 true。"),
    }),
    "R033@3.0": Rule("28b5674c936d9041b30cf4402afdd453efc89cc89f77b1b806c518933297db19", decide_r033, {
        "assembly_steps": Field(
            ["1 连接底座", "2 固定主体", "3 检查连接"],
            "逐行抄录组装说明中带编号的步骤原文，保留编号和文字；完整范围没有步骤用 absent，遮挡或不可读用 unknown。",
            nonempty_strings),
        "assembly_scan_complete": Field(True, "组装说明的全部步骤和编号都完整可辨才填 true。"),
    }),
    "R034@3.0": Rule("9b014993e212b2cb23c521ef55b1950e8b49bc1e6483a4a80884b641ae759f4a", decide_r034, {
        "instruction_text": Field(
            ["使用时不可拆卸", "收纳时可拆卸"],
            "逐行抄录与使用/收纳拆卸状态有关的说明原文，保留条件和对象；"
            "完整范围没有说明用 absent，遮挡或不可读用 unknown。",
            nonempty_strings),
        "instruction_scan_complete": Field(True, "所有相关说明文字都完整可辨才填 true。"),
    }, _applicability_r034),
    "R035@3.0": Rule("9fe865549a5b9fea1f6371873829aa9f7990e9389de7019dcfb56fee7cc6d692", decide_r035, {
        "wording": Field(["示例中文文案", "Example English wording"], "逐行抄写可能涉及干燥的中英文文案，保留大小写和空格。", nonempty_strings),
        "wording_scan_complete": Field(True, "所有可能印有此类文案的区域都完整可辨才填 true。"),
    }),
    "R036@3.0": Rule("65ce78a70bfd9f6dc9b28769bdd96cafbd84068bc023fbfa7bbee63889e14218", decide_r036, {
        "upright_text": Field(
            ["请勿倒置"],
            "逐行抄录可能涉及倒置的可见文案，保留否定词和原字；"
            "完整范围没有文案用 absent，遮挡或不可读用 unknown。",
            nonempty_strings),
        "upright_scan_complete": Field(True, "所有可能印有倒置文案的区域都完整可辨才填 true。"),
    }),
}
