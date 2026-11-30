"""进阶规则族共用的取证字段、判断定义和小型辅助函数。"""

from collections.abc import Callable
from dataclasses import dataclass

from ..checks import Check


@dataclass(frozen=True)
class Field:
    example: object
    instruction: str
    validator: Callable[[object], bool] | None = None
    example_page: int = 1


@dataclass(frozen=True)
class Rule:
    source_hash: str
    decide: Callable[[dict, dict], Check]
    fields: dict[str, Field]
    applicability: Callable[[dict], tuple[str, str]] | None = None


def raw_value(fact):
    return fact.raw_value if fact.observed else None


def rule_check(status, reason, *facts):
    return Check("1", status, reason, facts)


def nonempty_strings(value):
    return all(isinstance(item, str) and item.strip() for item in value)
