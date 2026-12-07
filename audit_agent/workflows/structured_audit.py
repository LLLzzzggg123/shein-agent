"""执行“模型取证、代码判定”的审核流程。

B001 先用申报判断适用性，需要视觉证据时才读取原图。已迁移的进阶规则从产物读取取证提示。
向工具发出取证请求后，先解析并核验事实来源。证据格式错误时追加反馈，再试一次。
结构化事实交给 business_rules 中对应的判断函数，随后输出比赛协议结果。
轨迹包含原始模型响应、事实状态、材料页、触发条款和结论。
调整取证重试、事实传递或轨迹格式时查看本文件。
"""

import json
from dataclasses import asdict

from ..business_rules.advanced.catalog import decode_facts, registered_rule
from ..business_rules.checks import FAIL, NOT_APPLICABLE, PASS, UNKNOWN
from ..business_rules.decision import Decision
from ..business_rules.evidence_schema import B001Evidence, Fact, decode_b001_evidence
from ..business_rules.packaging_certificate import applicability, decide_b001
from ..tools.visual_measurement import measure_fact_regions


def audit_b001(run, structured):
    sop = structured.sop
    evidence = None
    if applicability(run.task, sop)[0] == "applicable":
        evidence = _extract_b001(run, structured) if run.materials else B001Evidence.empty()
    fields, checks = decide_b001(run.task, sop, evidence)
    result = Decision.completed(fields["label"], fields["applicability"], fields["reason_code"],
                                fields["reason"], fields["evidence"], checks=checks)
    _trace_decision(run, "b001_rule_engine", sop["source_sha256"],
                    evidence.trace() if evidence is not None else None, result)
    return run.validate(result)


def _extract_b001(run, rule):
    context = run.context.metadata.get("material_context", {})
    prompt = run.policy.prompts.b001_evidence + "\n【材料来源与分组上下文】\n"
    prompt += json.dumps(context, ensure_ascii=False)
    return run.agents["evidence"].extract(run, prompt, "b001_evidence", decode_b001_evidence,
                                          attempts=1 + rule.retries, model=rule.model)


def audit_advanced(run, artifact):
    key = run.rule_key
    rule = registered_rule(key, artifact.variant)
    if rule.applicability is not None:
        outcome, reason = rule.applicability(run.task)
        if outcome not in ("applicable", "not_applicable", "unknown"):
            raise ValueError(f"{key} 适用性返回值无效")
        if outcome != "applicable":
            label = "pass" if outcome == "not_applicable" else "ambiguous"
            reason_code = ("rule_not_applicable" if outcome == "not_applicable"
                           else "advanced_applicability_unknown")
            result = Decision.completed(label, outcome, reason_code,
                                        reason or f"{key} 适用性为 {outcome}")
            _trace_decision(run, "advanced_applicability", artifact.source_sha256, None, result)
            return run.validate(result)
    if rule.precheck is not None:
        check = rule.precheck(run.task)
        if check is not None:
            return _advanced_result(run, artifact, check, {}, "advanced_precheck")
    if run.materials:
        metadata = run.context.metadata
        context = {name: metadata[name] for name in ("material_context", "target_field") if name in metadata}
        prompt = artifact.prompt + "\n【材料上下文】\n" + json.dumps(context, ensure_ascii=False)

        def decode(reply, pages, contracts):
            return decode_facts(reply, rule, pages, contracts)

        stage = "advanced_visual_relation" if artifact.variant == "visual_relation" else "advanced_evidence"
        facts = run.agents["evidence"].extract(run, prompt, stage, decode, attempts=2)
        measurements = {name: field.measure_boxes for name, field in rule.fields.items()
                        if field.measure_boxes and facts[name].observed}
        if measurements:
            text_regions = {name for name in measurements if rule.fields[name].text_regions}
            facts.update(measure_fact_regions(facts, measurements, run.load_images(), text_regions=text_regions))
    else:
        facts = {name: Fact(name, "not_inspected", None) for name in rule.fields}

    return _advanced_result(run, artifact, rule.decide(run.task, facts), facts, "advanced_rule_engine")


def _advanced_result(run, artifact, check, facts, stage):
    key = run.rule_key
    checks = [{"clause_id": check.clause, "result": check.status, "detail": check.detail,
               "evidence": check.evidence(), "rule_quote": artifact.text}]
    if check.status == NOT_APPLICABLE:
        result = Decision.completed("pass", "not_applicable", "rule_not_applicable",
                                    f"{key}：{check.detail}", checks=checks)
    else:
        label = {PASS: "pass", FAIL: "reject", UNKNOWN: "ambiguous"}[check.status]
        result = Decision.completed(label, "applicable", f"advanced_{check.status}",
                                    f"{key}：{check.detail}",
                                    _references(run.materials, check, facts), checks=checks)
    _trace_decision(run, stage, artifact.source_sha256,
                    {name: asdict(fact) for name, fact in facts.items()}, result)
    return run.validate(result)


def _references(materials, check, facts):
    refs = check.evidence() or [ref for fact in facts.values() for ref in fact.references()]
    if not refs and materials:
        first = materials[0]
        refs = [{"material_id": first["material_id"], "page_index": first["page_index"],
                 "fact": "已提交此页，取证结果未能定位决定性事实"}]
    unique = {json.dumps(ref, ensure_ascii=False, sort_keys=True): ref for ref in refs}
    return list(unique.values())[:1000]


def _trace_decision(run, stage, source_hash, facts, result):
    run.trace(stage, rule_id=run.task["rule_id"], rule_version=run.task["rule_version"],
              artifact_version=run.output["artifact_version"], source_sha256=source_hash,
              facts=facts, checks=list(result.checks), final_label=result.label, applicability=result.applicability)
