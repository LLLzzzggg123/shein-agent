"""F02 商品身份与型号。R007–R012 核对型号、套装覆盖和旧型号映射。"""

from ..capabilities import field_availability
from ..checks import FAIL, PASS, UNKNOWN
from ..comparisons import normalize_model
from .rule_definition import Field, Rule, nonempty_strings, rule_check


def _unavailable(fact, description):
    if field_availability(fact) == FAIL:
        return rule_check(FAIL, f"明确缺少{description}", fact)
    return rule_check(UNKNOWN, f"无法确认{description}", fact)


def _model_list(value):
    return bool(value) and all(isinstance(item, str) and normalize_model(item) for item in value)


def decide_r010(task, facts):
    """按主型号字段比较申报，保留主型号无法确认的状态。"""
    main, compatible = facts["main_model"], facts["compatible_models"]
    declared = task["metadata"].get("declared_model")
    if compatible.status == "absent" and main.observed:
        return rule_check(PASS, "完整范围只列出主型号，未同时列出兼容型号", main, compatible)
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少明确的申报型号", main)
    declared = normalize_model(declared)
    if main.observed:
        if normalize_model(main.raw_value) == declared:
            return rule_check(PASS, "申报型号与包装主型号一致", main)
        if not compatible.observed:
            return rule_check(UNKNOWN, "主型号与申报不同，无法确认是否同时列有兼容型号", main, compatible)
        return rule_check(FAIL, "主型号与申报不一致，兼容型号不可替代", main, compatible)
    if main.status == "absent" and compatible.observed:
        if any(normalize_model(item) == declared for item in compatible.raw_value):
            return rule_check(FAIL, "申报型号只在兼容列表中，明确无对应主型号", main, compatible)
    return rule_check(UNKNOWN, "包装主型号无法确认", main, compatible)


def decide_r007(task, facts):
    """包装型号须与申报型号按型号规则一致。"""
    package = facts["package_model"]
    declared = task["metadata"].get("declared_model")
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少明确的申报型号", package)
    if not package.observed:
        return _unavailable(package, "包装型号")
    if normalize_model(package.raw_value) == normalize_model(declared):
        return rule_check(PASS, "包装型号与申报型号一致", package)
    return rule_check(FAIL, "包装型号与申报型号不一致", package)


def _applicability_r008(task):
    declared = task["metadata"].get("declared_component_models")
    if not _model_list(declared):
        return "unknown", "缺少明确的申报组件型号清单"
    return "applicable", ""


def decide_r008(task, facts):
    """套装外包装的组件型号集合须等于申报集合。"""
    package = facts["package_component_models"]
    declared = task["metadata"].get("declared_component_models")
    if not _model_list(declared):
        return rule_check(UNKNOWN, "缺少明确的申报组件型号清单", package)
    expected = {normalize_model(item) for item in declared}
    if package.status == "absent":
        return rule_check(FAIL, "完整范围确认未列出组件型号", package)
    if not package.observed:
        return rule_check(UNKNOWN, "套装组件型号无法确认", package)
    actual = {normalize_model(item) for item in package.raw_value}
    if actual == expected:
        return rule_check(PASS, "组件型号集合与申报一致", package)
    return rule_check(FAIL, "组件型号缺少或多出申报型号", package)


def _applicability_r009(task):
    scenario = task["metadata"].get("scenario")
    if not isinstance(scenario, dict) or "independent_sale" not in scenario:
        return "unknown", "缺少 scenario.independent_sale"
    independent = scenario["independent_sale"]
    if not isinstance(independent, bool):
        return "unknown", "scenario.independent_sale 不是布尔值"
    if not independent:
        return "not_applicable", "商品未申报独立销售"
    return "applicable", ""


def decide_r009(task, facts):
    """独立销售的多件商品须有唯一、可读的序列号。"""
    serials, scan = facts["serial_numbers"], facts["serial_scan_complete"]
    if serials.observed:
        values = [item.strip() for item in serials.raw_value]
        if len(set(values)) != len(values):
            return rule_check(FAIL, "序列号存在重复", serials)
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "序列号检查范围不完整", serials, scan)
    if serials.status == "absent":
        return rule_check(FAIL, "每件商品都应有可读序列号", serials)
    if not serials.observed:
        return rule_check(UNKNOWN, "序列号无法确认", serials)
    values = [item.strip() for item in serials.raw_value]
    quantity = task["metadata"].get("declared_quantity")
    if quantity is not None:
        if type(quantity) is not int or quantity < 1:
            return rule_check(UNKNOWN, "申报数量无法确认", serials)
        if len(values) != quantity:
            return rule_check(FAIL, "序列号数量与申报件数不一致", serials)
    if not values:
        return rule_check(FAIL, "没有可读序列号", serials)
    return rule_check(PASS, "每件商品都有唯一的可读序列号", serials)


def _applicability_r011(task):
    old = task["metadata"].get("old_model")
    if not isinstance(old, str) or not normalize_model(old):
        return "unknown", "缺少 old_model"
    return "applicable", ""


def decide_r011(task, facts):
    """证明文件须明确写出旧型号到申报型号的一对一替代关系。"""
    models, relation, scan = (facts[name] for name in
                              ("proof_models", "replacement_explicit", "proof_scan_complete"))
    old = task["metadata"].get("old_model")
    declared = task["metadata"].get("declared_model")
    if not isinstance(old, str) or not normalize_model(old):
        return rule_check(UNKNOWN, "缺少 old_model", models)
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少申报型号", models)
    if not scan.observed or scan.raw_value is not True:
        return rule_check(UNKNOWN, "证明文件检查范围不完整", models, scan)
    if models.status == "absent":
        return rule_check(FAIL, "证明文件未列出型号", models)
    if not models.observed:
        return rule_check(UNKNOWN, "证明文件型号无法确认", models)
    normalized = {normalize_model(item) for item in models.raw_value}
    if normalize_model(old) not in normalized or normalize_model(declared) not in normalized:
        return rule_check(FAIL, "证明文件没有同时列出旧型号和申报型号", models)
    if not relation.observed:
        return rule_check(UNKNOWN, "替代关系无法确认", relation)
    if relation.raw_value:
        return rule_check(PASS, "证明文件明确写出一对一替代关系", models, relation)
    return rule_check(FAIL, "只同时列出两个型号，没有明确替代关系", models, relation)


def decide_r012(task, facts):
    """型号按字符身份比较，不接受 O/0 或 I/1 替代。"""
    package = facts["package_model"]
    declared = task["metadata"].get("declared_model")
    if not isinstance(declared, str) or not normalize_model(declared):
        return rule_check(UNKNOWN, "缺少明确的申报型号", package)
    if not package.observed:
        return _unavailable(package, "包装型号")
    if normalize_model(package.raw_value) == normalize_model(declared):
        return rule_check(PASS, "包装型号与申报型号字符身份一致", package)
    return rule_check(FAIL, "包装型号与申报型号字符身份不一致", package)


RULES = {
    "R007@3.0": Rule("3a405376ae92e2f74c3b4cfbdbc31ce6910be71c380bd1bac975a490e82abe0c", decide_r007, {
        "package_model": Field("EDU-753", "只读包装上明确标作“型号”的字段原文；完整区域没有该字段用 absent，遮挡或不可读用 unknown。"),
    }),
    "R010@3.0": Rule("5a2681927139b3c25d1ad78d7f43499fc9ded03da4992079969ce17d3e52708e", decide_r010, {
        "main_model": Field("示例主型号", "只读明确标作“主型号”的原文。遮挡时不可复制兼容型号，保留 occluded/unreadable。"),
        "compatible_models": Field(["示例兼容型号"], "逐项抄录明确位于兼容型号字段的型号。", nonempty_strings),
    }),
    "R008@3.0": Rule("b92f2e665bb9a9bddd87f64fe6f548cef5077ae0f9451a87f4c3ae316ec3982c", decide_r008, {
        "package_component_models": Field(
            ["EDU-753", "EDU-268"],
            "逐项抄录套装外包装列出的组件型号原文，重复项保留；列表不完整或遮挡用 unknown，完整范围没有型号用 absent。",
            _model_list),
    }, _applicability_r008),
    "R009@3.0": Rule("0bea41492fc9da854b53dbcc6f74db5d72a4a1f623cfa4510a61f0b2921c909a", decide_r009, {
        "serial_numbers": Field(
            ["SN-0001"],
            "逐件抄录独立销售商品上可读的序列号原文，保留重复值；没有序列号用 absent，遮挡或不可读用 unknown。",
            _model_list),
        "serial_scan_complete": Field(True, "所有申报独立销售的商品及序列号区域都完整可辨才填 true。"),
    }, _applicability_r009),
    "R011@3.0": Rule("770d639d6ae7663816dbf8a1768052ddd44a541884b6c66924a237ff09cc77bd", decide_r011, {
        "proof_models": Field(
            ["OLD-100", "EDU-753"],
            "逐项抄录证明文件中出现的型号原文，保留两个型号；没有型号用 absent，遮挡或列表不完整用 unknown。",
            _model_list),
        "replacement_explicit": Field(
            True,
            "证明文件是否明确写出旧型号到申报型号的一对一替代关系。只同时列出两个型号填 false；关系不明确或被遮挡用 unknown。"),
        "proof_scan_complete": Field(True, "证明文件的型号和替代关系区域都完整可辨才填 true。"),
    }, _applicability_r011),
    "R012@3.0": Rule("2defebffe3fbb1592ccdccdff06949e9eccd5b84de494d20292f8d2f31c2411d", decide_r012, {
        "package_model": Field("EDU-753", "只读包装上明确标作“型号”的字段原文；图像无法区分 O/0 或 I/1 时用 unknown。"),
    }),
}
