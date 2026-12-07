"""装配并运行 Agent 的 build、infer 和本地 evaluate 命令。

解析参数后将文件和依赖交给 workflows 中的应用工作流。
默认的千问工具在 make_tools 装配。更换工具提供方或增加命令行参数从这里入手。
"""

import argparse
import json
import os
from functools import partial
from pathlib import Path

from .agents.rule_interpreter import RuleInterpreter
from .contracts.official_protocol import load_official_tool
from .io.usage_report import usage_paths
from .plugins.registry import load_plugins
from .tools import ToolRegistry
from .tools.key_pool import configured_pool
from .tools.qwen_client import QwenClient
from .workflows.build import BuildWorkflow
from .workflows.evaluate import EvaluateWorkflow
from .workflows.infer import InferWorkflow


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROTOCOL_DIR = ROOT / "02_协议与评分" / "校验工具"


def load_env_file(path):
    """从仓库的 .env 读取配置，优先使用运行环境已有的值。"""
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


def protocol_directory():
    """定位单独解压的资料包，兼容直接在资料包根目录运行。"""
    path = os.environ.get("O2_PROTOCOL_DIR")
    if path:
        return Path(path)
    pack = os.environ.get("O2_PACK")
    if pack:
        return Path(pack) / "02_协议与评分" / "校验工具"
    nested = ROOT / "O2_AI商品审核官_资料包" / "02_协议与评分" / "校验工具"
    return nested if nested.is_dir() else DEFAULT_PROTOCOL_DIR


def make_client(policy, events, *, require_key=True):
    pool = configured_pool()
    if require_key and not pool.available():
        raise ValueError("请先配置 API 密钥槽位，或在 .env 或运行环境设置 OPENAI_API_KEY")
    return QwenClient("", events, ocr_prompt=policy["prompts"]["ocr_transcription"],
                      rule_prompt=policy["prompts"]["rule_analysis"], key_pool=pool)


def make_tools(policy, events, *, require_key=True):
    """集中装配命令行默认使用的工具。"""
    tools = ToolRegistry.from_client(make_client(policy, events, require_key=require_key))
    interpreter = RuleInterpreter(partial(tools.call, "chat"), policy["prompts"]["rule_analysis"])
    return tools.with_tool("analyze_rule", interpreter.interpret)


def build(args, contracts, path_digest):
    result = BuildWorkflow(contracts, path_digest, make_tools).run(
        args.rules, args.config, args.out, model=args.model, precompile=args.compile_plans
    )
    print(json.dumps(result, ensure_ascii=False))


def infer(args, contracts, path_digest):
    InferWorkflow(contracts, path_digest, make_tools).run(
        args.input, args.artifacts, args.out, memory_dir=args.memory_dir, routing=args.routing
    )
    report_path, _ = usage_paths(args.out)
    usage = contracts.strict_loads(report_path.read_text(encoding="utf-8"))
    cache = usage["api_cache"]
    result = {"calls": usage["calls"], "tokens": usage["tokens"]["total"],
              "cached_tokens": cache["cached_tokens"], "api_cache_hit_rate": cache["hit_rate"],
              "cache_coverage": cache["coverage"], "errors": usage["errors"], "usage_report": str(report_path)}
    print(json.dumps(result, ensure_ascii=False))


def evaluate(args, contracts, _path_digest):
    config = (contracts.strict_loads(args.plugin_config.read_text(encoding="utf-8"))
              if args.plugin_config is not None else None)
    workflow = EvaluateWorkflow(contracts, args.protocol_dir, load_plugins(config))
    workflow.run(args.plugin, args.inputs, args.outputs, args.references, args.out, timeout=args.plugin_timeout)


def main(argv=None):
    parser = argparse.ArgumentParser(description="O2 商品审核 Agent")
    parser.add_argument("--debug", action="store_true", help="显示命令级异常的完整 traceback")
    parser.add_argument("--protocol-dir", type=Path,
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

    evaluation_parser = commands.add_parser("evaluate", help="独立运行公开自评插件")
    evaluation_parser.add_argument("--plugin", required=True, help="插件 ID，默认提供 quality 和 evidence")
    evaluation_parser.add_argument("--inputs", type=Path, required=True)
    evaluation_parser.add_argument("--outputs", type=Path, required=True)
    evaluation_parser.add_argument("--references", type=Path, required=True)
    evaluation_parser.add_argument("--out", type=Path, required=True)
    evaluation_parser.add_argument("--plugin-config", type=Path, help="可选的插件注册配置")
    evaluation_parser.add_argument("--plugin-timeout", type=float, default=30, help="本地评估子进程时限，单位秒")
    evaluation_parser.set_defaults(run=evaluate)

    for command in (build_parser, infer_parser, evaluation_parser):
        command.add_argument("--debug", action="store_true", default=argparse.SUPPRESS,
                             help="显示命令级异常的完整 traceback")

    args = parser.parse_args(argv)
    try:
        load_env_file(ROOT / ".env")
        if args.protocol_dir is None:
            args.protocol_dir = protocol_directory()
        contracts = load_official_tool(args.protocol_dir, "contracts")
        path_digest = load_official_tool(args.protocol_dir, "artifact_hash").path_digest
        args.run(args, contracts, path_digest)
    except (ValueError, OSError, TypeError, KeyError) as error:
        if args.debug:
            raise
        parser.exit(1, f"审核 Agent 执行失败 · {error}\n")
    return 0
