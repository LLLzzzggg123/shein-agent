"""构建、读取和核对规则产物。"""

import hashlib
import json
import tempfile
from pathlib import Path

from .prompts import AUDIT_FORMAT, IMAGE_INSTRUCTIONS, OCR_AUDIT_INSTRUCTIONS, OCR_TRANSCRIPTION_PROMPT
from .protocol import write_json
from .rules import RULE_ANALYSIS_PROMPT, validate_plan


DEFAULT_PROMPTS = {
    "audit_format": AUDIT_FORMAT,
    "image": IMAGE_INSTRUCTIONS,
    "ocr_audit": OCR_AUDIT_INSTRUCTIONS,
    "ocr_transcription": OCR_TRANSCRIPTION_PROMPT,
    "rule_analysis": RULE_ANALYSIS_PROMPT,
}


def build_policy(rules, config, model=None):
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
              "model": model or config.get("model") or "qwen3.7-flash", "prompts": DEFAULT_PROMPTS.copy()}
    if any(not isinstance(policy[k], str) for k in ("model", "general", "supplement")):
        raise ValueError("model、general 和 supplement 须为字符串")
    return policy


def compile_plans(policy, client):
    """固定本次构建使用的分流。解读失败的规则版本采用原图。"""
    plans = {}
    failures = {}
    for key, rule_text in policy["rules"].items():
        rule_id, version = key.split("@", 1)
        rule = {"rule_id": rule_id, "version": version, "rule_text": rule_text,
                "general": policy["general"], "supplement": policy["supplement"]}
        try:
            plans[key] = client.analyze_rule(rule, policy["model"], key)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            failures[key] = str(error)[:200] or type(error).__name__
    policy["rule_plans"] = plans
    policy["rule_plan_failures"] = failures


def write_artifact(destination, policy, path_digest):
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"构建目录已存在 {destination}")
    data = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    version = "audit-" + hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audit-build-", dir=destination.parent) as temporary:
        engine = Path(temporary) / "engine"
        engine.mkdir()
        write_json(engine / "policy.json", policy | {"artifact_version": version})
        digest = path_digest(engine)
        entries = []
        for key in policy["rules"]:
            rule_id, rule_version = key.split("@", 1)
            entries.append({"rule_id": rule_id, "rule_version": rule_version, "artifact_version": version,
                            "path": "engine", "sha256": digest})
        write_json(engine.parent / "artifact_manifest.json", {"entries": entries})
        engine.parent.rename(destination)
    return version


def read_artifact(directory, contracts, path_digest):
    engine = directory / "engine"
    policy = contracts.strict_loads((engine / "policy.json").read_text(encoding="utf-8"))
    manifest = contracts.strict_loads((directory / "artifact_manifest.json").read_text(encoding="utf-8"))
    digest = path_digest(engine)
    entries = manifest["entries"]
    indexed = {f"{row['rule_id']}@{row['rule_version']}": row for row in entries}
    if len(indexed) != len(entries) or set(indexed) != set(policy["rules"]) or any(
        row["path"] != "engine" or row["sha256"] != digest or row["artifact_version"] != policy["artifact_version"]
        for row in entries
    ):
        raise ValueError("规则产物与 artifact_manifest.json 不一致")
    if not policy.get("model"):
        raise ValueError("构建产物里没有配置模型")
    # 旧版官方构建产物不包含 Agent 的提示词快照。
    policy.setdefault("prompts", DEFAULT_PROMPTS.copy())
    if "rule_plans" in policy:
        policy["rule_plans"] = {key: validate_plan(plan) for key, plan in policy["rule_plans"].items()}
    return policy
