"""F10 适用条件与规则边界。R060 处理材料载体与尺寸规则缺口。"""

from ..checks import FAIL, PASS, UNKNOWN
from .rule_definition import Field, Rule, rule_check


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
