"""验证公开开发集上“模型直接审核”与“模型取证、代码审核”的差异。

baseline 建立原图基线，各规则组分别运行。candidate 重新为进阶规则取证，并重放固定的 B001 响应。
diagnostic 和 replay 用已保存的模型原始响应检查格式或判断逻辑，评分环节才读取参考结论。
每个阶段保存源输入、规则产物、预测、轨迹、用量和评分报告。API 次数由同一工作目录累计。
可用 --source 选择当时的源码快照，便于复现旧实验。
"""

import argparse
import fcntl
import getpass
import json
import os
import sys
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "text": {"R014", "R035", "R041", "R048"},
    "pairing": {"R010", "R050"},
    "layout": {"R021", "R026"},
    "supplement": {"R005"},
    "underspecified": {"R060"},
}
MODEL = "qwen3.7-flash"
LIMIT = 200


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("stages", nargs="+", choices=["baseline", *GROUPS, "diagnostic", "candidate", "carrier", "replay"])
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    source = args.source.resolve()
    sys.path.insert(0, str(source))
    # 历史实验保存了当时的源码目录，仍可用它复现原始构建。
    if (source / "audit_agent" / "workflows").is_dir():
        from audit_agent.io.rule_artifacts import build_policy, read_artifact, write_artifact
        from audit_agent.tools.qwen_client import QwenClient
        from audit_agent.workflows.audit_pipeline import AuditPipeline
        if (source / "audit_agent" / "contracts").is_dir():
            from audit_agent.contracts.official_protocol import load_official_tool, write_json, write_rows
        else:
            from audit_agent.io.official_protocol import load_official_tool, write_json, write_rows
        from audit_agent.workflows.rule_plan_cache import RuleMemory
    else:
        from audit_agent.artifacts import build_policy, read_artifact, write_artifact
        from audit_agent.client import QwenClient
        from audit_agent.pipeline import AuditPipeline
        from audit_agent.protocol import load_official_tool, write_json, write_rows
        from audit_agent.rules import RuleMemory

    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    if any((work / stage).exists() for stage in args.stages):
        parser.error("阶段输出已存在，请使用未运行的阶段")
    tools_dir = ROOT / "02_协议与评分" / "校验工具"
    dev = ROOT / "03_公开开发集"
    demo = ROOT / "04_最小对接样例"
    contracts = load_official_tool(tools_dir, "contracts")
    path_digest = load_official_tool(tools_dir, "artifact_hash").path_digest
    inputs = contracts.read_rows(dev / "inputs" / "audit_inputs.jsonl", False)
    rule_rows = contracts.read_rows(demo / "rules.jsonl", False)
    config = contracts.strict_loads((demo / "config.json").read_text(encoding="utf-8"))
    key = ""
    if any(stage not in ("diagnostic", "replay") for stage in args.stages):
        key = os.environ.get("OPENAI_API_KEY") or getpass.getpass("Qwen credential (hidden): ")
    budget_path = work / "api_count.txt"
    count = int(budget_path.read_text(encoding="utf-8")) if budget_path.exists() else 0
    budget_lock = Lock()
    retry_remaining = None

    class BudgetClient(QwenClient):
        def post(self, url, payload, *, uid, stage, timeout):
            nonlocal count, retry_remaining
            with budget_lock, budget_path.with_suffix(".lock").open("a", encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                count = int(budget_path.read_text(encoding="utf-8")) if budget_path.exists() else 0
                if self.events and retry_remaining is not None:
                    if retry_remaining <= 0:
                        raise RuntimeError("experiment_retry_budget_exhausted")
                    retry_remaining -= 1
                if count >= LIMIT:
                    raise RuntimeError("experiment_api_budget_exhausted")
                count += 1
                temp = budget_path.with_suffix(".tmp")
                temp.write_text(str(count) + "\n", encoding="utf-8")
                temp.replace(budget_path)
            return super().post(url, payload, uid=uid, stage=stage, timeout=min(timeout, 90))

    class ReplayClient:
        def __init__(self, responses, events):
            self.responses = deque(responses)
            self.events = events

        def chat(self, content, *, model, uid, stage, json_format=False):
            if not self.responses:
                raise RuntimeError("no_more_recorded_evidence")
            record = self.responses.popleft()
            if record["stage"] != stage:
                raise RuntimeError("recorded_stage_mismatch")
            self.events.append({"audit_unit_id": uid, "stage": stage, "model": model, "replayed": True})
            return record["response"]

    def run_case(policy, memory, case, replays, replay_b001):
        events, traces = [], []
        uid = case["audit_unit_id"]
        if uid in replays or (replay_b001 and case["rule_id"] == "B001"):
            client = ReplayClient(replays.get(uid, ()), events)
        else:
            client = BudgetClient(key, events)
        pipe = AuditPipeline(policy, memory, client, contracts, events, traces, routing="image")
        row = pipe.audit(case, dev / "inputs")
        return row, events, traces

    for stage in args.stages:
        selected = GROUPS.get(stage)
        if stage == "carrier":
            selected = {"R060"}
        cases = [case for case in inputs if selected is None or case["rule_id"] in selected]
        if stage == "diagnostic":
            cases = [case for case in cases if case["rule_id"] != "B001"]
        by_id = {case["audit_unit_id"]: case["rule_id"] for case in cases}
        replays = defaultdict(list)
        source_stages = {
            "diagnostic": list(GROUPS),
            "candidate": ["baseline"],
            "replay": ["baseline", "candidate", "carrier"],
        }.get(stage, ())
        for source_stage in source_stages:
            for trace in contracts.read_rows(work / source_stage / "trace.jsonl", False):
                allowed_stages = ("b001_evidence",) if source_stage == "baseline" else ("advanced_evidence",)
                if stage == "replay" and source_stage == "candidate" and by_id[trace["audit_unit_id"]] == "R060":
                    continue
                if trace.get("stage") in allowed_stages:
                    replays[trace["audit_unit_id"]].append(trace)
        replay_b001 = stage in ("candidate", "replay")
        retry_remaining = None
        if stage in ("candidate", "carrier"):
            fresh = sum(case["rule_id"] != "B001" for case in cases)
            if LIMIT - count < fresh:
                raise RuntimeError("剩余预算不足以为每条进阶任务重取一次证据")
            retry_remaining = LIMIT - count - fresh
        if stage == "replay":
            # 所有样例都使用此前按阶段约定收集的响应，缺记录时保留错误。
            for case in cases:
                replays.setdefault(case["audit_unit_id"], [])
        folder = work / stage
        folder.mkdir()
        build_config = config | {"advanced_structured_rules": []} if stage == "baseline" else config
        created = build_policy(rule_rows, build_config, MODEL)
        version = write_artifact(folder / "artifact", created, path_digest)
        policy = read_artifact(folder / "artifact", contracts, path_digest)
        memory = RuleMemory(folder / "rule-memory")
        write_rows(folder / "inputs.jsonl", cases)
        print(f"{stage} START {len(cases)} tasks {version} calls_used={count}", flush=True)
        results = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for index, item in enumerate(pool.map(lambda case: run_case(policy, memory, case, replays, replay_b001), cases), 1):
                results.append(item)
                if item[0]["execution_status"] == "error":
                    print(f"{stage} {item[0]['rule_id']} error {item[0]['error_code']}", flush=True)
                if index % 8 == 0 or index == len(cases):
                    print(f"{stage} {index}/{len(cases)} calls_used={count}", flush=True)

        predictions = [row for row, _, _ in results]
        events = [event for _, case_events, _ in results for event in case_events]
        write_rows(folder / "predictions.jsonl", predictions)
        write_rows(folder / "trace.jsonl", (trace for _, _, logs in results for trace in logs))
        write_rows(folder / "usage.jsonl", events)
        sys.path.insert(0, str(tools_dir))
        from quality import metric

        case_ids = {case["audit_unit_id"] for case in cases}
        references = [row for row in contracts.read_rows(dev / "references" / "audit_gold.jsonl", False)
                      if row["audit_unit_id"] in case_ids]
        scores = metric(references, predictions, cases)
        usage = Counter()
        for event in events:
            usage.update({k: v for k, v in (event.get("usage") or {}).items() if k.endswith("_tokens") and type(v) is int})
        live_calls = sum(not event.get("replayed", False) for event in events)
        report = {"model": MODEL, "artifact_version": version, "api_calls": live_calls,
                  "replayed_responses": len(events) - live_calls, "replay_b001": replay_b001,
                  "token_usage": dict(usage), "score": scores}
        if stage != "baseline":
            prev = [row for row in contracts.read_rows(work / "baseline" / "predictions.jsonl", False)
                    if row["audit_unit_id"] in case_ids]
            baseline = metric(references, prev, cases)
            correct_before, correct_now = set(baseline["correct_ids"]), set(scores["correct_ids"])
            report["baseline"] = baseline
            report["gained"] = [row["audit_unit_id"] for row in references if row["audit_unit_id"] in correct_now - correct_before]
            report["lost"] = [row["audit_unit_id"] for row in references if row["audit_unit_id"] in correct_before - correct_now]
        write_json(folder / "report.json", report)
        print(f"{stage} DONE {scores['correct']}/{scores['all']} Q={scores['quality']:.4f} "
              f"errors={scores['error']} calls={live_calls} replayed={len(events) - live_calls} gained={len(report.get('gained', []))} "
              f"lost={len(report.get('lost', []))}", flush=True)


if __name__ == "__main__":
    main()
