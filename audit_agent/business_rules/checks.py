"""定义规则判断函数使用的检查状态和结果结构。

Check 保存条款编号、检查状态、理由和参与判断的事实。
evidence() 将这些事实的来源转换为审核输出可用的材料引用。
PRIORITY 给 B001 的多项检查提供冲突、违规、未知和满足的优先次序。
"""

from dataclasses import dataclass


PASS, FAIL, UNKNOWN, CONFLICT, NOT_APPLICABLE = (
    "satisfied", "violated", "unknown", "conflict", "not_applicable")
PRIORITY = {CONFLICT: 0, FAIL: 1, UNKNOWN: 2, PASS: 3}


@dataclass(frozen=True)
class Check:
    clause: str
    status: str
    detail: str
    facts: tuple = ()

    def evidence(self):
        return [ref for fact in self.facts for ref in fact.references()]
