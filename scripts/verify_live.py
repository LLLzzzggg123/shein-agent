#!/usr/bin/env python3
"""Check the API slots or run a paid public audit in an isolated database."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit_agent.io.usage_report import usage_paths
from audit_agent.tools.key_pool import configured_pool
from audit_product.services.live import MESSAGES, check_connection
from audit_product.services.rules import RuleService
from audit_product.services.runs import AUDIT_UNIT, RULE_ID, RULE_VERSION, RunService
from audit_product.storage import ProductStore, open_database


class VerificationError(RuntimeError):
    pass


def verify_audit(db, model):
    runs = RunService(db)
    runs.initialize()
    RuleService(db).import_official()
    batch_id = runs.submit()
    deadline = monotonic() + 330
    while monotonic() < deadline:
        task = next(row for row in runs.list_runs() if row["batch_id"] == batch_id)
        if task["status"] in ("failed", "succeeded"):
            break
        sleep(0.25)
    else:
        raise VerificationError("等待单条审核超时。")

    if task["error_code"] == "http_401":
        print(f"跳过实时验证。{MESSAGES['invalid_key']}")
        return 2
    if task["status"] != "succeeded" or task["workbench_mode"] != "live":
        raise VerificationError("公开样例的实时审核未完成，请到工作台运行连通自检。")

    result = runs.result(task["attempt_id"])
    audit, usage = result["audit"], result["usage"]
    if ((audit["audit_unit_id"], audit["rule_id"], audit["rule_version"]) != (AUDIT_UNIT, RULE_ID, RULE_VERSION)
            or audit["execution_status"] != "completed" or audit["label"] not in ("pass", "reject", "ambiguous")
            or "demo_source" in result):
        raise VerificationError("数据库中缺少有效的实时审核结论。")

    with open_database(db) as connection:
        attempt = ProductStore(connection).get_attempt(task["attempt_id"])
    if not attempt["result_ref"]:
        raise VerificationError("数据库中缺少审核产物引用。")
    run_dir = (db.parent / attempt["result_ref"]).parent
    _, details = usage_paths(run_dir / "predictions.jsonl")
    calls = runs.contracts.read_rows(details, False)
    completed = [call for call in calls if not call["error"]]
    tokens = [call["total_tokens"] for call in calls if call["total_tokens"] is not None]
    if (usage["calls"] != len(calls) or len(completed) != 1 or not tokens
            or any(call["audit_unit_id"] != AUDIT_UNIT or call["model"] != model for call in calls)
            or round(sum(call["latency_ms"] for call in calls), 3) != usage["latency_ms"]
            or sum(tokens) != usage["tokens"]):
        raise VerificationError("数据库与逐次调用明细中的模型、耗时或 Token 用量不一致。")
    print(f"实时验证通过。{RULE_ID}@{RULE_VERSION} 结论 {audit['label']} 已入库。"
          f"已核对 {len(calls)} 次请求、{usage['tokens']:,} Token、{usage['latency_ms']:.0f} 毫秒。")
    return 0


def verify_pool():
    pool = configured_pool(prefer_pool=True)
    status = pool.snapshot()
    if status.config_error:
        print(status.config_error)
        return 1
    slots = [slot for slot in status.slots if slot.mask]
    if not slots:
        print("没有已填的 API 密钥槽位。")
        return 2
    failed = False
    for slot in slots:
        result = check_connection(pool=pool, slot=slot.number)
        reachable = {True: "可达", False: "不可达", None: "未检测"}[result.reachable]
        access = {"ok": "通过", "forbidden": "拒绝", "model_unavailable": "不可用"}.get(
            result.status, "未确认")
        duration = "—" if result.latency_ms is None else f"{result.latency_ms:.0f} 毫秒"
        print(f"槽位 {slot.number} · {slot.mask} · 网关{reachable} · 模型 {result.model}"
              f" 权限{access} · 单次耗时 {duration} · {result.message}")
        failed |= result.status != "ok"
    return int(failed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pool-check", action="store_true", help="逐槽位检查网关和审核模型权限")
    if parser.parse_args(argv).pool_check:
        return verify_pool()
    check = check_connection()
    if check.status in ("missing_key", "invalid_key", "api_keys_invalid"):
        print(f"跳过实时验证。{check.message}")
        return 2
    if check.status != "ok":
        print(f"实时验证未通过。{check.message}")
        return 1
    try:
        with TemporaryDirectory(prefix="o2-verify-live-") as folder:
            return verify_audit(Path(folder) / "verify.sqlite", check.model)
    except VerificationError as error:
        print("实时验证未通过。", error, sep="")
        return 1
    except Exception:
        print("实时验证未通过。工作台未能读写公开样例、数据库或用量记录。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
