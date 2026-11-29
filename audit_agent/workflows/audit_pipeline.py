"""调度单条审核任务，并统一输出校验、错误与追踪标识。

CLI 或实验脚本传入冻结规则、工具、任务输入和日志容器。
AuditPipeline 使用任务的 rule_id 与 rule_version 选中 B001、进阶结构化或直接审核。
AuditRun 把读取材料、调用模型、记录事件和校验结果提供给各分支共用。
网络、文件和格式异常最终记录成比赛协议的 error。业务证据不足由分支返回 ambiguous。
调整审核分支的选择条件时从这里入手。
"""

import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..agents import default_agents
from ..business_rules.audit_policy import AdvancedRule, AuditPolicy, PackagingRule
from ..business_rules.decision import Decision
from ..contracts.official_protocol import decision_fields
from ..core.context import AgentState, RunContext
from ..core.registry import Registry
from ..tools import ToolRegistry
from ..tools.image_loader import image_materials
from .direct_audit import audit_direct
from .structured_audit import audit_advanced, audit_b001

AUDIT_ERRORS = (ValueError, KeyError, TypeError, OSError, RuntimeError)


@dataclass(frozen=True)
class AuditRun:
    """一次任务共用的输入、工具和日志。"""

    task: dict
    inputdir: Path
    context: RunContext[AuditPolicy]
    tools: ToolRegistry
    agents: Registry
    contracts: object
    output: dict
    state: AgentState

    @property
    def policy(self) -> AuditPolicy:
        return self.context.config

    @property
    def uid(self):
        return self.context.task_id

    @property
    def rule_key(self):
        return f"{self.task['rule_id']}@{self.task['rule_version']}"

    @property
    def materials(self):
        return self.task["materials"]

    def load_images(self):
        return self.tools.call("image_loader", self.task, self.inputdir)

    def event(self, stage, **details):
        self.state.events.append({"audit_unit_id": self.uid, "stage": stage, **details})

    def trace(self, stage, **details):
        self.state.traces.append({"audit_unit_id": self.uid, "trace_id": self.context.trace_id,
                                  "stage": stage, **details})

    def chat(self, content, *, stage, attempt, model=None):
        reply = self.tools.call("chat", content, model=self.policy.model if model is None else model,
                                uid=self.uid, stage=stage, json_format=True)
        self.trace(stage, attempt=attempt, response=reply)
        return reply

    def validate(self, result):
        errors = self.contracts.prediction_errors(self.output | decision_fields(result), self.task,
                                                   self.policy.artifact_version)
        if errors:
            raise ValueError(", ".join(errors))
        return result


class AuditPipeline:
    def __init__(self, policy, memory, client, contracts, events, traces, *, routing="conservative",
                 tools=None, agents=None, run_id=None):
        self.policy = policy if isinstance(policy, AuditPolicy) else AuditPolicy.from_record(policy)
        self.memory = memory
        configured_tools = tools if tools is not None else ToolRegistry.from_client(client)
        self.tools = (configured_tools if "image_loader" in configured_tools
                      else configured_tools.with_tool("image_loader", image_materials))
        self.agents = default_agents() if agents is None else agents
        self.contracts = contracts
        self.state = AgentState(events, traces)
        self.run_id = run_id or uuid.uuid4().hex
        self.routing = routing

    def audit(self, task, inputdir):
        started = time.monotonic()
        context = RunContext.for_task(self.run_id, task, self.policy)
        output = {key: task[key] for key in ("audit_unit_id", "rule_id", "rule_version")}
        output.update(artifact_version=self.policy.artifact_version, trace_id=context.trace_id,
                      latency_ms=0, cost_units=None)
        run = AuditRun(task, inputdir, context, self.tools, self.agents, self.contracts, output, self.state)
        try:
            result = self._audit(run)
        except AUDIT_ERRORS as error:
            message = str(error).strip()[:200] or type(error).__name__
            result = Decision.failed(message)
        return output | decision_fields(result) | {"latency_ms": (time.monotonic() - started) * 1000}

    def _audit(self, run):
        rule = self.policy.rules[run.rule_key]
        if isinstance(rule, PackagingRule):
            return audit_b001(run, rule)
        if isinstance(rule, AdvancedRule):
            return audit_advanced(run, rule)
        return audit_direct(run, rule, self.memory, self.routing)
