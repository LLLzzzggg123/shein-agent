"""校验冻结产物的结构，并为每个规则版本生成唯一的运行时路由。"""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType

from .rule_plan import validate_plan


def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"policy.{field} 须为对象")
    return value


def _text(value, field, *, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"policy.{field} 须为{'字符串' if allow_empty else '非空字符串'}")
    return value


@dataclass(frozen=True)
class AuditPrompts:
    audit_format: str
    image: str
    ocr_audit: str
    ocr_transcription: str
    rule_analysis: str
    b001_evidence: str

    @classmethod
    def from_record(cls, value, *, needs_packaging):
        prompts = _object(value, "prompts")
        fields = ("audit_format", "image", "ocr_audit", "ocr_transcription", "rule_analysis")
        required = [_text(prompts.get(name), f"prompts.{name}") for name in fields]
        evidence = prompts.get("b001_evidence")
        if evidence is not None or needs_packaging:
            evidence = _text(evidence, "prompts.b001_evidence")
        return cls(*required, evidence or "")


@dataclass(frozen=True)
class DirectRule:
    text: str
    precompiled: bool
    plan: dict | None
    plan_failure: str


@dataclass(frozen=True)
class PackagingRule:
    text: str
    sop: dict
    model: str
    retries: int


@dataclass(frozen=True)
class AdvancedRule:
    text: str
    source_sha256: str
    prompt: str
    variant: str = "facts"


@dataclass(frozen=True)
class AuditPolicy:
    rules: Mapping[str, DirectRule | PackagingRule | AdvancedRule]
    model: str
    general: str
    supplement: str
    prompts: AuditPrompts
    artifact_version: str

    @classmethod
    def from_record(cls, value):
        record = _object(value, "root")
        rules = _object(record.get("rules"), "rules")
        if not rules:
            raise ValueError("policy.rules 不能为空")
        packaging = _object(record.get("structured_rules", {}), "structured_rules")
        advanced = _object(record.get("advanced_rules", {}), "advanced_rules")
        specs = _object(record.get("rule_specs", {}), "rule_specs")
        if packaging.keys() & advanced.keys():
            raise ValueError("同一规则版本存在两个结构化实现")
        if specs.keys() != (packaging.keys() | advanced.keys()) or specs.keys() - rules.keys():
            raise ValueError("policy.rule_specs 必须与结构化实现逐项对应，请用当前代码重新 build")

        precompiled = "rule_plans" in record
        plans = _object(record.get("rule_plans", {}), "rule_plans")
        failures = _object(record.get("rule_plan_failures", {}), "rule_plan_failures")
        direct_keys = rules.keys() - specs.keys()
        if ((failures and not precompiled) or (plans.keys() | failures.keys()) - direct_keys
            or plans.keys() & failures.keys()):
            raise ValueError("预编译计划与直接审核规则不匹配")

        routes = {}
        for key, text in rules.items():
            if not isinstance(key, str) or key.count("@") != 1 or not all(part.strip() for part in key.split("@")):
                raise ValueError("policy.rules 的键须为规则编号@版本")
            text = _text(text, f"rules.{key}")
            if key in specs:
                routes[key] = _structured_route(key, text, specs[key], packaging, advanced)
            else:
                plan = validate_plan(plans[key]) if key in plans else None
                failure = _text(failures.get(key, "no_compiled_plan"), f"rule_plan_failures.{key}")
                routes[key] = DirectRule(text, precompiled, plan, failure)
        return cls(
            MappingProxyType(routes), _text(record.get("model"), "model"),
            _text(record.get("general"), "general", allow_empty=True),
            _text(record.get("supplement"), "supplement", allow_empty=True),
            AuditPrompts.from_record(record.get("prompts"), needs_packaging=bool(packaging)),
            _text(record.get("artifact_version"), "artifact_version"),
        )


def _structured_route(key, text, value, packaging, advanced):
    spec = _object(value, f"rule_specs.{key}")
    rule_id, version = key.split("@")
    mode = "packaging_certificate" if key in packaging else "advanced"
    if (spec.get("rule_id"), spec.get("rule_version"), spec.get("execution_mode")) != (rule_id, version, mode):
        raise ValueError(f"policy.rule_specs.{key} 的编号、版本或执行路线与实现不匹配")
    if mode == "packaging_certificate":
        record = _object(packaging[key], f"structured_rules.{key}")
        sop = _object(record.get("sop"), f"structured_rules.{key}.sop")
        build = _object(record.get("build_policy"), f"structured_rules.{key}.build_policy")
        config = _object(build.get("model_and_tool_config"), f"structured_rules.{key}.model_and_tool_config")
        retries = config.get("fact_extraction_retries")
        if type(retries) is not int or retries < 0:
            raise ValueError(f"policy.structured_rules.{key} 的取证重试次数须为非负整数")
        if (sop.get("rule_id"), sop.get("rule_version")) != (rule_id, version):
            raise ValueError(f"policy.structured_rules.{key} 的 SOP 版本不匹配")
        _check_source(key, sop, spec)
        return PackagingRule(text, deepcopy(sop), _text(config.get("model"), f"structured_rules.{key}.model"), retries)
    record = _object(advanced[key], f"advanced_rules.{key}")
    source = _check_source(key, record, spec)
    variant = record.get("variant", "facts")
    if variant not in ("facts", "visual_relation"):
        raise ValueError(f"policy.advanced_rules.{key}.variant 无效")
    return AdvancedRule(text, source, _text(record.get("prompt"), f"advanced_rules.{key}.prompt"), variant)


def _check_source(key, artifact, spec):
    fingerprint = _text(artifact.get("source_sha256"), f"structured source.{key}")
    if fingerprint != spec.get("source_sha256"):
        raise ValueError(f"policy.rule_specs.{key} 的原文摘要与实现不匹配")
    return fingerprint
