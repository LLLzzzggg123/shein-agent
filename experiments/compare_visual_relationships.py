"""在两套数据上比较常规结构化取证和局部视觉关系判断。

每套数据先完整运行常规产物，再运行视觉变体覆盖的任务。对照中的
其它结果沿用同一次常规实跑，两种产物与逐条记录分别保留。
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import getpass
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from audit_agent.business_rules.advanced.catalog import VISUAL_RULES
from audit_agent.contracts.official_protocol import load_official_tool, write_json, write_rows
from audit_agent.io.rule_artifacts import build_policy, load_audit_artifact, write_artifact
from audit_agent.io.usage_report import UsageMeter
from audit_agent.tools.qwen_client import QwenClient
from audit_agent.workflows.audit_pipeline import AuditPipeline

DATASETS = {
    "official": ROOT / "03_公开开发集",
    "synthetic": ROOT / "result/synthetic-advanced/combined",
}
PROTOCOL = ROOT / "02_协议与评分/校验工具"
OFFICIAL_CONFIG = ROOT / "04_最小对接样例"
MODEL = "qwen3.7-flash"
BLOCKING_ERRORS = {"http_401", "http_402", "http_403", "http_429"}


class ExperimentClient(QwenClient):
    def post(self, url, payload, *, uid, stage, timeout):
        return super().post(url, payload, uid=uid, stage=stage, timeout=min(timeout, 90))


def _key(task):
    return f"{task['rule_id']}@{task['rule_version']}"


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _prepare(out, contracts, digest):
    rules = contracts.read_rows(OFFICIAL_CONFIG / "rules.jsonl", False)
    config = contracts.strict_loads((OFFICIAL_CONFIG / "config.json").read_text(encoding="utf-8"))
    policies = {}
    for mode in ("current", "visual"):
        settings = config | {"advanced_visual_relation_rules": "all"} if mode == "visual" else config
        artifact = out / mode / "artifact"
        if not artifact.exists():
            write_artifact(artifact, build_policy(rules, settings, MODEL), digest)
        record, policy = load_audit_artifact(artifact, contracts, digest)
        assert len(record["advanced_rules"]) == 60 and len(record["structured_rules"]) == 2
        active = {name for name, row in record["advanced_rules"].items() if row.get("variant") == "visual_relation"}
        assert active == (set(VISUAL_RULES) if mode == "visual" else set())
        policies[mode] = policy
    return policies


def _append(stream, row):
    stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    stream.flush()


def _scoped_run(directory, mode, policy, tasks, assets, api_key, contracts, workers):
    """每条任务结束即落盘。网关拒绝时，下一次仅重跑未完成的任务。"""
    directory.mkdir(parents=True, exist_ok=True)
    ids = {t["audit_unit_id"] for t in tasks}
    path = directory / "responses.jsonl"
    rows = contracts.read_rows(path, True)
    completed = {entry["prediction"]["audit_unit_id"]: entry for entry in rows}
    if len(rows) != len(completed) or not set(completed) <= ids:
        raise ValueError("实验恢复记录和任务清单不一致")
    if any(entry["prediction"]["artifact_version"] != policy.artifact_version for entry in rows):
        raise ValueError("实验恢复记录的产物版本不一致")

    run_id = uuid4().hex

    def run(task):
        events, traces = [], []
        pipeline = AuditPipeline(policy, None, ExperimentClient(api_key, events), contracts,
                                 events, traces, routing="image", run_id=run_id)
        item = pipeline.audit(task, assets)
        return {"prediction": item, "events": events, "traces": traces}

    with path.open("a", encoding="utf-8") as responsefile, (
        directory / "gateway-errors.jsonl").open("a", encoding="utf-8") as errorfile:

        def record(entry):
            errors = {event.get("error") for event in entry["events"]}
            if errors & BLOCKING_ERRORS:
                _append(errorfile, entry)
                return False
            uid = entry["prediction"]["audit_unit_id"]
            _append(responsefile, entry)
            completed[uid] = entry
            n = len(completed)
            if n == 1 or n % 20 == 0 or n == len(tasks):
                print(f"{directory.parent.name}/{mode}: {n}/{len(tasks)}", flush=True)
            return True

        pending = [task for task in tasks if task["audit_unit_id"] not in completed]
        if pending and not completed:
            result = run(pending[0])
            if not record(result):
                raise RuntimeError(f"{directory.parent.name}/{mode} 网关拒绝，已保存进度")
            pending = pending[1:]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, len(pending), workers):
                batch = pending[start:start + workers]
                success = [record(entry) for entry in pool.map(run, batch)]
                if not all(success):
                    raise RuntimeError(f"{directory.parent.name}/{mode} 网关拒绝，已保存进度")

    ordered = [completed[task["audit_unit_id"]] for task in tasks]
    predictions = [entry["prediction"] for entry in ordered]
    assert all(not contracts.prediction_errors(p, t, policy.artifact_version)
               for p, t in zip(predictions, tasks, strict=True))
    events = [event for entry in ordered for event in entry["events"]]
    write_rows(directory / "predictions.jsonl", predictions)
    write_rows(directory / "trace.jsonl", [trace for entry in ordered for trace in entry["traces"]])
    write_rows(directory / "api-events.jsonl", events)
    meter = UsageMeter()
    meter.record_events(events)
    usage = meter.write(directory / "usage.json", directory / "usage.jsonl",
                        extra={"model": MODEL, "tasks": len(tasks), "artifact_version": policy.artifact_version})
    return predictions, usage


def _evaluate(folder, tasks, dataset, current, visual, policies, contracts):
    from quality import contrasts, metric

    baseline, base_usage = current
    replacement, visual_usage = visual
    refs = contracts.read_rows(dataset / "references/audit_gold.jsonl", False)
    refs_by_id = {r["audit_unit_id"]: r for r in refs}
    affected = {r["audit_unit_id"]: r for r in replacement}
    assert set(affected) == {r["audit_unit_id"] for r in tasks if _key(r) in VISUAL_RULES}

    combined = [affected.get(r["audit_unit_id"], r) for r in baseline]
    versions = {_key(t): policies["current"].artifact_version for t in tasks}
    challenger_versions = {key: policies["visual"].artifact_version if key in VISUAL_RULES else version
                           for key, version in versions.items()}
    scoped_inputs = [r for r in tasks if r["audit_unit_id"] in affected]
    scoped_refs = [r for r in refs if r["audit_unit_id"] in affected]
    baseline_scope = [r for r in baseline if r["audit_unit_id"] in affected]
    full_a, full_b = (metric(refs, entries, tasks, artifact_ids) for entries, artifact_ids in
                      ((baseline, versions), (combined, challenger_versions)))
    part_a = metric(scoped_refs, baseline_scope, scoped_inputs, versions)
    part_b = metric(scoped_refs, replacement, scoped_inputs, challenger_versions)

    def brief(score):
        return {key: score[key] for key in ("all", "correct", "accuracy", "quality", "error", "invalid", "missing")}

    correct_a, correct_b = (set(score["correct_ids"]) for score in (part_a, part_b))
    gained, lost = correct_b - correct_a, correct_a - correct_b
    per_rule = {}
    for rid in sorted({r["rule_id"] for r in scoped_refs}):
        ids = {r["audit_unit_id"] for r in scoped_refs if r["rule_id"] == rid}
        per_rule[rid] = {"all": len(ids), "current": len(ids & correct_a), "visual": len(ids & correct_b)}
    usage_by_scope = Counter(
        {"calls": sum(row["calls"] for uid, row in base_usage["by_task"].items() if uid in affected),
         "tokens": sum(row["tokens"]["total"] or 0 for uid, row in base_usage["by_task"].items() if uid in affected)}
    )
    report = {
        "dataset": folder.name,
        "model": MODEL,
        "current": brief(full_a),
        "visual_hybrid": brief(full_b),
        "changed_rule_tasks": {"current": brief(part_a), "visual": brief(part_b), "by_rule": per_rule},
        "gained": len(gained), "lost": len(lost), "shared_live_predictions": len(tasks) - len(affected),
        "usage": {
            "full_current": {"calls": base_usage["calls"], "tokens": base_usage["tokens"]["total"]},
            "changed_current": dict(usage_by_scope),
            "changed_visual": {"calls": visual_usage["calls"], "tokens": visual_usage["tokens"]["total"]},
        },
    }
    groups_path = dataset / "references/contrast_groups.jsonl"
    if groups_path.is_file():
        records = contracts.read_rows(groups_path, False)
        groups = [{"group_id": r["case_group"], "rule_id": r["rule_id"], "members": r["audit_unit_ids"]}
                  for r in records]
        report["contrast_groups"] = {"all": len(groups)}
        for name, rows, expected in (("current", baseline, versions), ("visual_hybrid", combined, challenger_versions)):
            _, details = contrasts(refs, rows, tasks, groups, expected)
            report["contrast_groups"][name] = sum(r["correct"] for r in details)
    index_a = {r["audit_unit_id"]: r for r in baseline_scope}
    cases = [{"audit_unit_id": uid, "rule_id": affected[uid]["rule_id"],
              "reference": refs_by_id[uid], "current": index_a[uid], "visual": affected[uid],
              "current_correct": uid in correct_a, "visual_correct": uid in correct_b}
             for uid in sorted(set(affected) - (correct_a & correct_b))]
    write_rows(folder / "visual-paired-predictions.jsonl", combined)
    write_json(folder / "cases-to-review.json", cases)
    write_json(folder / "comparison.json", report)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--datasets", nargs="+", choices=DATASETS.keys(), default=list(DATASETS))
    args = parser.parse_args()
    if args.workers < 1 or len(set(args.datasets)) != len(args.datasets):
        parser.error("并发须正数，数据集不能重复")
    args.out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(PROTOCOL))
    contracts = load_official_tool(PROTOCOL, "contracts")
    digest = load_official_tool(PROTOCOL, "artifact_hash").path_digest
    policies = _prepare(args.out, contracts, digest)
    key = os.environ.get("OPENAI_API_KEY", "").strip() or getpass.getpass("Qwen API key: ").strip()
    if not key:
        raise RuntimeError("missing_api_key")
    started = time.monotonic()
    reports = {}
    for name in args.datasets:
        dataset = DATASETS[name]
        tasks = contracts.read_rows(dataset / "inputs/audit_inputs.jsonl", False)
        assert all(not contracts.input_errors(t) for t in tasks)
        assert len(tasks) == len({t["audit_unit_id"] for t in tasks})
        chosen = [task for task in tasks if _key(task) in VISUAL_RULES]
        folder = args.out / name
        base_result = _scoped_run(folder / "current", "current", policies["current"], tasks,
                                  dataset / "inputs", key, contracts, args.workers)
        visual_result = _scoped_run(folder / "visual", "visual", policies["visual"], chosen,
                                    dataset / "inputs", key, contracts, args.workers)
        reports[name] = _evaluate(folder, tasks, dataset, base_result, visual_result, policies, contracts)
    write_json(args.out / "summary.json", {"reports": reports, "seconds": round(time.monotonic() - started, 2)})


if __name__ == "__main__":
    main()
