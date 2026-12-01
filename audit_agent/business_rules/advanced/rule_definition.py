"""进阶规则族共用的取证字段、判断定义和小型辅助函数。"""

from collections.abc import Callable
from dataclasses import dataclass

from ..checks import Check
from ..comparisons import normalize_text
from ..evidence_schema import Fact, Source


@dataclass(frozen=True)
class Field:
    example: object
    instruction: str
    validator: Callable[[object], bool] | None = None
    example_page: int = 1
    page_records: bool = False
    measure_boxes: tuple[str, ...] = ()
    text_regions: bool = False


@dataclass(frozen=True)
class Rule:
    source_hash: str
    decide: Callable[[dict, dict], Check]
    fields: dict[str, Field]
    applicability: Callable[[dict], tuple[str, str]] | None = None
    precheck: Callable[[dict], Check | None] | None = None


def raw_value(fact):
    return fact.raw_value if fact.observed else None


def rule_check(status, reason, *facts):
    return Check("1", status, reason, facts)


def nonempty_strings(value):
    return all(isinstance(item, str) and item.strip() for item in value)


def text_value(value):
    return normalize_text(value) or None if isinstance(value, str) else None


def declaration(task, name):
    """读取申报字段。场景子对象也用于存放声明项，缺失时保持未知。"""
    metadata = task["metadata"]
    if name in metadata:
        return metadata[name]
    scenario = metadata.get("scenario")
    return scenario.get(name) if isinstance(scenario, dict) else None


def material_context(task, material):
    contexts = task["metadata"].get("material_context")
    context = contexts.get(material["material_id"]) if isinstance(contexts, dict) else None
    return context if isinstance(context, dict) else {}


def source_fact(material, name, value):
    """以清单中的真实材料为已知申报事实建立引用。"""
    return Fact(name, "observed", value, (Source(material["material_id"], material["page_index"]),))


def recorded_pages(task, fact):
    """对已通过解码检查的逐页记录，返回原任务中的材料对象。"""
    for row in raw_value(fact) or ():
        yield task["materials"][row["page"] - 1], row


def record_field(example, instruction, validators, *, measure_boxes=(), text_regions=False):
    """多对象事实携带各自的会话页号，便于逐条核对材料来源。"""
    def valid(rows):
        return all(isinstance(row, dict) and set(row) == {"page", *validators}
                   and all(test(row[key]) for key, test in validators.items()) for row in rows)

    instruction += (" 每条记录的 page 为其实际来源的材料索引；sources 覆盖所有记录的页。"
                    "扫描完整且无对应对象时用空数组，证据不足时使用相应状态。")
    return Field([{"page": 1, **example}], instruction, valid, page_records=True,
                 measure_boxes=measure_boxes, text_regions=text_regions)


def maybe_bool(value):
    return value is None or type(value) is bool


def maybe_text(value):
    return value is None or text_value(value) is not None


def facts_from_roles(task, fact, *roles):
    """确认已引用的证据都来自当前条款要求的材料角色。"""
    permitted = {(m["material_id"], m["page_index"]) for m in task["materials"] if m["role"] in roles}
    return bool(fact.sources) and all((s.material_id, s.page_index) in permitted for s in fact.sources)
