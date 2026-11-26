"""自研 Agent 的命令入口。"""

import argparse
import json
import os
from pathlib import Path

from .artifacts import build_policy, compile_plans, read_artifact, write_artifact
from .client import QwenClient
from .pipeline import AuditPipeline
from .protocol import load_official_tool, write_rows
from .rules import RuleMemory


ROOT = Path(__file__).resolve().parent.parent


def load_env_file(path):
    """读取 .env，只填充尚未设置的环境变量。"""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not key or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ[key] = value


load_env_file(ROOT / ".env")
PACK_DIR = Path(os.environ.get("O2_PACK") or ROOT / "O2_AI商品审核官_资料包")
DEFAULT_PROTOCOL_DIR = PACK_DIR / "02_协议与评分" / "校验工具"


def make_client(policy, events):
    key = os.environ.get("OPENAI_API_KEY")
    if not key or not key.strip():
        raise ValueError("请在 .env 或运行环境设置 OPENAI_API_KEY")
    return QwenClient(key.strip(), events, ocr_prompt=policy["prompts"]["ocr_transcription"],
                      rule_prompt=policy["prompts"]["rule_analysis"])


def build(args, contracts, path_digest):
    config = contracts.strict_loads(args.config.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("构建配置须为 JSON 对象")
    policy = build_policy(contracts.read_rows(args.rules, False), config, args.model)
    if args.out.exists() or args.out.is_symlink():
        raise ValueError(f"构建目录已存在 {args.out}")
    events_path = Path(str(args.out) + ".build.jsonl")
    events = []
    if args.compile_plans:
        if events_path.exists() or events_path.is_symlink():
            raise ValueError(f"构建日志已存在 {events_path}")
        compile_plans(policy, make_client(policy, events))
    version = write_artifact(args.out, policy, path_digest)
    if args.compile_plans:
        write_rows(events_path, events)
    print(json.dumps({"artifact_version": version, "rules": len(policy["rules"]),
                      "compiled": len(policy.get("rule_plans", {})),
                      "plan_failures": len(policy.get("rule_plan_failures", {}))}, ensure_ascii=False))


def infer(args, contracts, path_digest):
    policy = read_artifact(args.artifacts, contracts, path_digest)
    tasks = contracts.read_rows(args.input, False)
    seen = set()
    for index, task in enumerate(tasks, 1):
        errors = contracts.input_errors(task)
        if errors:
            raise ValueError(f"第 {index} 条任务格式错误 {', '.join(errors)}")
        uid = task["audit_unit_id"]
        if uid in seen:
            raise ValueError(f"重复的任务 ID {uid}")
        seen.add(uid)

    memory_dir = args.memory_dir or args.out.parent / ".rule-memory"
    artifact_dir = args.artifacts.resolve()
    output_paths = [args.out, Path(str(args.out) + ".trace.jsonl"), Path(str(args.out) + ".memory.jsonl")]
    if any(path.exists() or path.is_symlink() for path in output_paths):
        raise ValueError("输出已存在，请选择新的输出路径")
    if any(path.resolve().is_relative_to(artifact_dir) for path in output_paths + [memory_dir]):
        raise ValueError("运行输出和规则缓存必须位于构建产物目录外")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    events, traces = [], []
    pipeline = AuditPipeline(policy, RuleMemory(memory_dir), make_client(policy, events), contracts,
                             events, traces, routing=args.routing)
    outputs = [pipeline.audit(task, args.input.parent) for task in tasks]
    for path, rows in zip(output_paths[1:] + output_paths[:1], (traces, events, outputs)):
        write_rows(path, rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description="O2 商品审核 Agent")
    parser.add_argument("--protocol-dir", type=Path,
                        default=Path(os.environ.get("O2_PROTOCOL_DIR", DEFAULT_PROTOCOL_DIR)),
                        help="官方校验工具所在目录，也可以用 O2_PROTOCOL_DIR 指定")
    commands = parser.add_subparsers(dest="command", required=True)

    build_parser = commands.add_parser("build", help="从公开规则构建版本化产物")
    build_parser.add_argument("--rules", type=Path, required=True)
    build_parser.add_argument("--config", type=Path, required=True)
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--model", help="覆盖配置中的模型，缺省使用 qwen3.7-flash")
    build_parser.add_argument("--compile-plans", action="store_true", help="调用模型，把规则分析冻结进产物")
    build_parser.set_defaults(run=build)

    infer_parser = commands.add_parser("infer", help="审核任务并生成协议 JSONL")
    infer_parser.add_argument("--input", type=Path, required=True)
    infer_parser.add_argument("--artifacts", type=Path, required=True)
    infer_parser.add_argument("--out", type=Path, required=True)
    infer_parser.add_argument("--memory-dir", type=Path, help="未预编译规则的本地缓存，默认位于输出旁的 .rule-memory")
    infer_parser.add_argument("--routing", choices=("image", "hybrid", "conservative"), default="conservative")
    infer_parser.set_defaults(run=infer)

    args = parser.parse_args(argv)
    try:
        contracts = load_official_tool(args.protocol_dir, "contracts")
        path_digest = load_official_tool(args.protocol_dir, "artifact_hash").path_digest
        args.run(args, contracts, path_digest)
    except (ValueError, OSError, TypeError, KeyError) as error:
        parser.exit(1, f"审核 Agent 执行失败 · {error}\n")
    return 0
