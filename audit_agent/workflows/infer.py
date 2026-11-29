"""校验审核批次，逐条调度，并保存比赛预测和运行报告。"""

from pathlib import Path

from ..contracts.official_protocol import write_rows
from ..io.rule_artifacts import load_audit_artifact
from ..io.usage_report import UsageMeter, usage_paths
from .audit_pipeline import AuditPipeline
from .rule_plan_cache import RuleMemory


class InferWorkflow:
    def __init__(self, contracts, path_digest, tool_factory, *, agents=None):
        self.contracts = contracts
        self.path_digest = path_digest
        self.tool_factory = tool_factory
        self.agents = agents

    def run(self, input_path, artifacts, out, *, memory_dir=None, routing="conservative"):
        record, policy = load_audit_artifact(artifacts, self.contracts, self.path_digest)
        tasks = self.contracts.read_rows(input_path, False)
        self._validate_tasks(tasks)

        memory_dir = memory_dir or out.parent / ".rule-memory"
        artifact_dir = artifacts.resolve()
        trace_path = Path(f"{out}.trace.jsonl")
        events_path = Path(f"{out}.memory.jsonl")
        reports = usage_paths(out)
        output_paths = (out, trace_path, events_path, *reports)
        if any(path.exists() or path.is_symlink() for path in output_paths):
            raise ValueError("输出已存在，请选择新的输出路径")
        if any(path.resolve().is_relative_to(artifact_dir) for path in (*output_paths, memory_dir)):
            raise ValueError("运行输出和规则缓存必须位于构建产物目录外")
        out.parent.mkdir(parents=True, exist_ok=True)

        events, traces = [], []
        meter = UsageMeter()
        tools = self.tool_factory(record, events, require_key=False)
        pipeline = AuditPipeline(policy, RuleMemory(memory_dir), None, self.contracts, events, traces,
                                 routing=routing, tools=tools, agents=self.agents)
        outputs = [pipeline.audit(task, input_path.parent) for task in tasks]
        write_rows(trace_path, traces)
        write_rows(events_path, events)
        meter.record_events(events)
        meter.write(*reports, extra={"artifact_version": policy.artifact_version, "tasks": len(tasks),
                                     "run_id": pipeline.run_id, "routing": routing, "mode": "infer"})
        write_rows(out, outputs)
        return outputs

    def _validate_tasks(self, tasks):
        seen = set()
        for index, task in enumerate(tasks, 1):
            errors = self.contracts.input_errors(task)
            if errors:
                raise ValueError(f"第 {index} 条任务格式错误 {', '.join(errors)}")
            uid = task["audit_unit_id"]
            if uid in seen:
                raise ValueError(f"重复的任务 ID {uid}")
            seen.add(uid)
