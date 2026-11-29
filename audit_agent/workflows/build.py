"""构建规则产物，可选地预编译直接审核的分流计划。"""

from pathlib import Path

from ..contracts.official_protocol import write_rows
from ..io.rule_artifacts import build_policy, compile_plans, write_artifact
from ..io.usage_report import UsageMeter, usage_paths


class BuildWorkflow:
    def __init__(self, contracts, path_digest, tool_factory):
        self.contracts = contracts
        self.path_digest = path_digest
        self.tool_factory = tool_factory

    def run(self, rules_path, config_path, out, *, model=None, precompile=False):
        config = self.contracts.strict_loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("构建配置须为 JSON 对象")
        policy = build_policy(self.contracts.read_rows(rules_path, False), config, model)
        if out.exists() or out.is_symlink():
            raise ValueError(f"构建目录已存在 {out}")

        if precompile:
            prefix = Path(f"{out}.build")
            events_path = Path(f"{prefix}.jsonl")
            reports = usage_paths(prefix)
            if any(path.exists() or path.is_symlink() for path in (events_path, *reports)):
                raise ValueError(f"构建日志已存在 {events_path}")
            events = []
            meter = UsageMeter()
            needs_model = bool(set(policy["rules"]) - set(policy.get("rule_specs", {})))
            tools = self.tool_factory(policy, events, require_key=needs_model)
            compile_plans(policy, tools=tools)

        version = write_artifact(out, policy, self.path_digest)
        result = {"artifact_version": version, "rules": len(policy["rules"]),
                  "compiled": len(policy.get("rule_plans", {})),
                  "plan_failures": len(policy.get("rule_plan_failures", {}))}
        if precompile:
            write_rows(events_path, events)
            meter.record_events(events)
            usage = meter.write(*reports, extra=result | {"mode": "build"})
            cache = usage["api_cache"]
            result.update(calls=usage["calls"], tokens=usage["tokens"]["total"],
                          cached_tokens=cache["cached_tokens"], api_cache_hit_rate=cache["hit_rate"],
                          usage_report=str(reports[0]))
        return result
