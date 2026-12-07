"""把规则原文和运行配置打包成可校验、可复现的审核产物。

build_policy 建立规则版本索引，选择结构化规则与直接审核规则，并冻结提示词和实现哈希。
可选的 compile_plans 会为直接审核规则预先生成取证和分流计划。
write_artifact 写入规则策略和 artifact_manifest.json，B001 的两个版本各有 SOP 与建设配置。
infer 通过 read_artifact 核对目录、文件哈希、规则版本和运行依赖后再执行。
调整构建配置、产物结构或版本检查时从这里入手。
"""

import hashlib
import json
import tempfile
from pathlib import Path

from ..agents.prompts import (AUDIT_FORMAT, B001_EVIDENCE_PROMPT, IMAGE_INSTRUCTIONS,
                              OCR_AUDIT_INSTRUCTIONS, OCR_TRANSCRIPTION_PROMPT, RULE_ANALYSIS_PROMPT)
from ..business_rules.advanced.catalog import RULES as ADVANCED_RULES, VISUAL_RULES, registered_rule, rule_artifact
from ..business_rules.audit_policy import AuditPolicy
from ..business_rules.packaging_certificate import build_spec, compile_sop
from ..business_rules.rule_spec import RuleSpec
from ..config import audit_model
from ..contracts.official_protocol import write_json
from ..tools import ToolRegistry


DEFAULT_PROMPTS = {
    "audit_format": AUDIT_FORMAT,
    "image": IMAGE_INSTRUCTIONS,
    "ocr_audit": OCR_AUDIT_INSTRUCTIONS,
    "ocr_transcription": OCR_TRANSCRIPTION_PROMPT,
    "rule_analysis": RULE_ANALYSIS_PROMPT,
}


def _runtime_dependencies():
    """按包内相对路径记录推理实现。新加入的规则或工具文件也会计入。"""
    package = Path(__file__).resolve().parents[1]
    code = [source for name in ("agents", "business_rules", "contracts", "core", "tools", "workflows")
            for source in (package / name).rglob("*.py")]
    code.extend((package / "cli.py", package / "config.py", package / "io" / "rule_artifacts.py"))
    return {source.relative_to(package).as_posix(): hashlib.sha256(source.read_bytes()).hexdigest()
            for source in sorted(code)}


def _rule_specs(packaging, advanced):
    specs = {}
    for key, artifact in packaging.items():
        sop = artifact["sop"]
        required = dict.fromkeys((*sop["required_label_fields"], *sop["required_certificate_fields"],
                                  "package_photo", "carrier", "connected", "voided"))
        spec = RuleSpec(sop["rule_id"], sop["rule_version"], "packaging_certificate", sop["source_sha256"],
                        sop["applicability"], tuple(required), tuple(sop["source_quotes"]),
                        tuple(sop["decision_order"]))
        specs[key] = spec.to_record()
    for key, artifact in advanced.items():
        rule_id, version = key.split("@", 1)
        rule = registered_rule(key, artifact.get("variant", "facts"))
        applicability = ({"function": rule.applicability.__name__}
                         if rule.applicability is not None else {})
        checks = ((rule.precheck.__name__, rule.decide.__name__) if rule.precheck is not None
                  else (rule.decide.__name__,))
        order = ("precheck", "rule_check") if rule.precheck is not None else ("rule_check",)
        spec = RuleSpec(rule_id, version, "advanced", artifact["source_sha256"], applicability,
                        tuple(rule.fields), checks, order)
        specs[key] = spec.to_record()
    return specs


def build_policy(rules, config, model=None):
    """从公开规则和构建配置生成审核策略，结构化规则按版本启用。"""
    indexed = {}
    for row in rules:
        if not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key].strip()
                                            for key in ("rule_id", "version", "rule_text")):
            raise ValueError("规则须包含非空的 rule_id、version 和 rule_text")
        key = f"{row['rule_id']}@{row['version']}"
        if key in indexed:
            raise ValueError(f"规则版本重复 {key}")
        indexed[key] = row["rule_text"]
    if not indexed:
        raise ValueError("规则文件为空")
    policy = {"rules": indexed, "general": config.get("general", ""), "supplement": config.get("supplement", ""),
              "model": model or config.get("model") or audit_model(), "prompts": DEFAULT_PROMPTS.copy()}
    if any(not isinstance(policy[k], str) for k in ("model", "general", "supplement")):
        raise ValueError("model、general 和 supplement 须为字符串")
    dependencies = _runtime_dependencies()
    mode = config.get("b001_mode", "structured")
    if mode not in ("structured", "direct"):
        raise ValueError("b001_mode 须为 structured 或 direct")
    if mode == "structured":
        structured = {}
        for key, source in indexed.items():
            sop = compile_sop(key, source)
            if sop is not None:
                structured[key] = {"sop": sop, "build_policy": build_spec(sop, policy, dependencies)}
        if structured:
            policy["structured_rules"] = structured
            policy["prompts"]["b001_evidence"] = B001_EVIDENCE_PROMPT
    selection = config.get("advanced_structured_rules", "all")
    if selection == "all":
        selection = ADVANCED_RULES
    elif not isinstance(selection, list) or any(not isinstance(key, str) or key not in ADVANCED_RULES for key in selection):
        raise ValueError("advanced_structured_rules 须为 all 或已实现的规则版本列表")
    enabled = {key for key in selection if key in indexed}
    visual = config.get("advanced_visual_relation_rules", [])
    if visual == "all":
        visual = enabled & VISUAL_RULES.keys()
    elif (not isinstance(visual, list)
          or any(not isinstance(key, str) or key not in VISUAL_RULES or key not in enabled for key in visual)):
        raise ValueError("advanced_visual_relation_rules 须为 all 或已启用的视觉关系规则版本列表")
    advanced = {key: rule_artifact(key, indexed[key], variant="visual_relation" if key in visual else "facts")
                for key in selection if key in enabled}
    if advanced:
        policy["advanced_rules"] = advanced
        policy["advanced_dependencies"] = dependencies
    specs = _rule_specs(policy.get("structured_rules", {}), advanced)
    if specs:
        policy["rule_specs"] = specs
    return policy


def compile_plans(policy, client=None, *, tools=None):
    """固定本次构建使用的分流。解读失败的规则版本采用原图。"""
    tools = tools if tools is not None else ToolRegistry.from_client(client)
    plans = {}
    failures = {}
    for key, rule_text in policy["rules"].items():
        if key in policy.get("structured_rules", {}) or key in policy.get("advanced_rules", {}):
            continue
        rule_id, version = key.split("@", 1)
        rule = {"rule_id": rule_id, "version": version, "rule_text": rule_text,
                "general": policy["general"], "supplement": policy["supplement"]}
        try:
            plans[key] = tools.call("analyze_rule", rule, policy["model"], key)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            failures[key] = str(error)[:200] or type(error).__name__
    policy["rule_plans"] = plans
    policy["rule_plan_failures"] = failures


def _manifest_path(key, policy):
    if key in policy.get("structured_rules", {}):
        return "b001/" + key.split("@", 1)[1]
    return "engine"


def write_artifact(destination, policy, path_digest):
    """先在临时目录生成各版本文件和哈希清单，再提交整个目录。"""
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"构建目录已存在 {destination}")
    data = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    version = "audit-" + hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]
    frozen_policy = policy | {"artifact_version": version}
    AuditPolicy.from_record(frozen_policy)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audit-build-", dir=destination.parent) as temporary:
        engine = Path(temporary) / "engine"
        engine.mkdir()
        write_json(engine / "policy.json", frozen_policy)
        digest = path_digest(engine)
        entries = []
        for key in policy["rules"]:
            rule_id, rule_version = key.split("@", 1)
            path = _manifest_path(key, policy)
            entry_digest = digest
            if path != "engine":
                folder = engine.parent / path
                folder.mkdir(parents=True)
                structured = policy["structured_rules"][key]
                write_json(folder / "sop.json", structured["sop"])
                write_json(folder / "build_policy.json", structured["build_policy"] | {"engine_sha256": digest})
                entry_digest = path_digest(folder)
            entries.append({"rule_id": rule_id, "rule_version": rule_version, "artifact_version": version,
                            "path": path, "sha256": entry_digest})
        write_json(engine.parent / "artifact_manifest.json", {"entries": entries})
        engine.parent.rename(destination)
    return version


def read_artifact(directory, contracts, path_digest):
    """核对产物并返回 JSON 兼容的策略记录，供已有实验使用。"""
    return load_audit_artifact(directory, contracts, path_digest)[0]


def load_audit_artifact(directory, contracts, path_digest):
    """核对并一起返回原始策略记录和已编译的运行时策略。"""
    engine = directory / "engine"
    policy = contracts.strict_loads((engine / "policy.json").read_text(encoding="utf-8"))
    if not isinstance(policy, dict):
        raise ValueError("policy 须为对象")
    # 旧版官方直接审核产物不包含 Agent 的提示词快照。
    if not policy.get("structured_rules") and not policy.get("advanced_rules"):
        policy.setdefault("prompts", DEFAULT_PROMPTS.copy())
    runtime = AuditPolicy.from_record(policy)
    manifest = contracts.strict_loads((directory / "artifact_manifest.json").read_text(encoding="utf-8"))
    digest = path_digest(engine)
    entries = manifest["entries"]
    indexed = {f"{row['rule_id']}@{row['rule_version']}": row for row in entries}
    if len(indexed) != len(entries) or set(indexed) != set(policy["rules"]) or any(
        row["path"] != _manifest_path(key, policy) or row["artifact_version"] != policy["artifact_version"]
        for key, row in indexed.items()
    ):
        raise ValueError("规则产物与 artifact_manifest.json 不一致")
    structured_rules = policy.get("structured_rules", {})
    advanced = policy.get("advanced_rules", {})
    dependencies = _runtime_dependencies() if structured_rules or advanced else {}
    if structured_rules:
        if (directory / "b001").is_symlink() or set(structured_rules) - set(indexed):
            raise ValueError("B001 产物目录或版本无效")
    for key, row in indexed.items():
        if key not in structured_rules:
            if row["sha256"] != digest:
                raise ValueError("共享规则产物哈希不一致")
            continue
        frozen = structured_rules[key]
        folder = directory / row["path"]
        if frozen["build_policy"]["dependencies"] != dependencies:
            raise ValueError(f"{key} 的运行代码与构建产物的依赖不同，请用当前代码重新 build")
        if (frozen["sop"] != compile_sop(key, policy["rules"][key])
            or row["sha256"] != path_digest(folder)
            or frozen["sop"] != contracts.strict_loads((folder / "sop.json").read_text(encoding="utf-8"))
            or (frozen["build_policy"] | {"engine_sha256": digest}) != contracts.strict_loads(
                (folder / "build_policy.json").read_text(encoding="utf-8"))):
            raise ValueError(f"{key} 结构化规则产物或运行依赖不一致")
    if advanced and policy.get("advanced_dependencies") != dependencies:
        raise ValueError("进阶规则的运行代码与构建产物的依赖不同，请用当前代码重新 build")
    if any(
        key not in policy["rules"] or key not in ADVANCED_RULES
        or (frozen.get("variant") == "visual_relation" and key not in VISUAL_RULES)
        or frozen != rule_artifact(key, policy["rules"][key], variant=frozen.get("variant", "facts"))
        for key, frozen in advanced.items()
    ):
        raise ValueError("进阶规则产物与规则配置不一致")
    if policy.get("rule_specs", {}) != _rule_specs(structured_rules, advanced):
        raise ValueError("结构化规则的 RuleSpec 与冻结实现不一致")
    if "rule_plans" in policy:
        policy["rule_plans"] = {key: runtime.rules[key].plan for key in policy["rule_plans"]}
    return policy, runtime
