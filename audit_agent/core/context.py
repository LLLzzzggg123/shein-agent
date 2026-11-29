"""定义一次运行的标识和共享事件容器，供工作流与 Agent 共用。"""

import uuid
from dataclasses import dataclass
from typing import Generic, TypeVar

C = TypeVar("C")


@dataclass(frozen=True)
class RunContext(Generic[C]):
    run_id: str
    task_id: str
    trace_id: str
    config: C
    metadata: dict

    @classmethod
    def for_task(cls, run_id, task, config):
        return cls(run_id, task["audit_unit_id"], uuid.uuid4().hex, config, task["metadata"])


@dataclass
class AgentState:
    """汇集同一批次的原始事件和可按 trace_id 查询的任务轨迹。"""

    events: list
    traces: list
