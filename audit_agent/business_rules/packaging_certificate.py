"""执行 B001 可充电桌面灯包装标签、附签和关联证明核验。

构建时，compile_sop 核对任务指定版本的官方原文哈希，并冻结适用条件、条款和尺寸阈值。
运行时，applicability 先用申报判断市场、类别和供电方式，得到是否需要视觉证据。
decide_b001 接收解析后的标签与证明事实，按冲突、明确不符合、证据不足、全部满足的顺序判定。
3.0 的包装长边阈值为 100 mm，3.1 为 80 mm。包装尺寸读取申报值，附签连接来自材料。
返回官方结果和逐项检查轨迹。修改 B001 口径应同时核对条款原文和双版本离线测试。
"""

import hashlib
import re
from dataclasses import replace
from itertools import combinations, product
from math import isfinite

from .checks import Check, CONFLICT, FAIL, PASS, PRIORITY, UNKNOWN
from .comparisons import normalize_model, normalize_text, parse_date


_VERSIONS = {
    "B001@3.0": ("8633de02123ef0fa38892a7b073d7ff9e0e1f4ebe39a736f75bdf1ee6247ce49", 100),
    "B001@3.1": ("42ceaff58e295838d378e4df844d4ec597e0308f1bef9a9b7e4726e5327770d0", 80),
}


def compile_sop(key, text):
    """用指定版本的官方规则原文生成可检查的条款配置。"""
    version = _VERSIONS.get(key)
    if version is None:
        return None
    source_hash, threshold = version
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != source_hash:
        raise ValueError(f"{key} 原文与已实现的公开版本不一致")
    quotes = re.split(r"(?m)^[1-6]\. ", text)
    return {
        "rule_id": "B001",
        "rule_version": key.split("@")[1],
        "source_sha256": source_hash,
        "source_quotes": {str(i): quote.strip() for i, quote in enumerate(quotes)},
        "applicability": {"market": "Q", "category": "桌面灯", "power_mode": "可充电"},
        "small_package_threshold_mm": threshold,
        "material_number_pattern": r"QLAB-[0-9]{6}",
        "required_label_fields": ["model", "material_number"],
        "required_certificate_fields": ["material_number", "covered_models", "start_date", "end_date"],
        "decision_order": ["applicability", "conflict", "violated", "unknown", "satisfied"],
    }


def build_spec(sop, policy, dependencies):
    return {
        "rule_id": sop["rule_id"],
        "rule_version": sop["rule_version"],
        "source_sha256": sop["source_sha256"],
        "implementation_mode": "evidence_based",
        "dependencies": dependencies,
        "model_and_tool_config": {"model": policy["model"], "route": "image", "fact_extraction_retries": 1},
        "data_requirements": ["申报信息", "包装实拍与附签视图", "关联证明各页"],
        "labeling_plan": "逐实体标注原始字段、可读性、作废标记、同标签归属及连接，保留材料与源页",
        "atomic_capabilities": ["normalize_text", "normalize_model", "parse_date", "exact_threshold",
                                "material_conflict", "cross_material_match", "decision_resolver"],
        "quality_gates": ["双版本同证据边界", "逐条款离线回归", "官方输出协议校验"],
        "promotion_conditions": ["冻结的同批任务对照无新增联合错误"],
        "rollback_conditions": ["出现新增联合错误或执行错误时切回上一个构建产物"],
    }


def applicability(task, sop):
    """先排除申报中明确不满足的条件，再报告仍缺失的条件。"""
    missing = []
    mismatches = []
    for field, expected in sop["applicability"].items():
        raw = task["metadata"].get(field)
        if not isinstance(raw, str) or not normalize_text(raw):
            missing.append(field)
        elif normalize_text(raw) != expected:
            mismatches.append(field)
    if mismatches:
        return "not_applicable", "申报条件不符合：" + "、".join(mismatches)
    if missing:
        return "unknown", "无法确定适用性，缺少明确申报：" + "、".join(missing)
    return "applicable", "申报市场、类别和供电方式均满足"


def _value(fact, normalize=normalize_text):
    return normalize(fact.raw_value) if fact.observed else None


def _check_field(clause, fact, description, predicate):
    if fact.observed:
        valid = predicate(fact.raw_value)
        status = UNKNOWN if valid is None else PASS if valid else FAIL
        detail = {PASS: "满足", FAIL: "不满足", UNKNOWN: "因其他条件未知而无法核验"}[status]
    elif fact.status == "absent":
        status, detail = FAIL, "确认缺失"
    else:
        status, detail = UNKNOWN, "证据不足"
    return Check(clause, status, f"{description}{detail}", (fact,))


def _all(checks):
    return min(checks, key=lambda check: PRIORITY[check.status])


def _any(clause, checks, scan, description):
    match = next((check for check in checks if check.status == PASS), None)
    if match is not None:
        return replace(match, clause=clause, detail=f"存在合格{description}", facts=(scan, *match.facts))
    if (not scan.observed or scan.raw_value is not True) and scan.status != "absent":
        return Check(clause, UNKNOWN, f"{description}的检查范围不完整", (scan,))
    if not checks:
        return Check(clause, FAIL, f"未提交或未发现有效{description}", (scan,))
    status = UNKNOWN if any(check.status == UNKNOWN for check in checks) else FAIL
    relevant = [check for check in checks if check.status == status]
    first = relevant[0]
    return replace(first, facts=(scan, *(fact for check in relevant for fact in check.facts)))


def _potentially_active(record):
    return not (record["voided"].observed and record["voided"].raw_value is True)


def _liveness(record, clause):
    fact = record["voided"]
    if fact.status == "absent" or (fact.observed and fact.raw_value is False):
        return Check(clause, PASS, "确认未标注作废", (fact,))
    return Check(clause, UNKNOWN, "作废状态无法确认", (fact,))


def _only_design_sources(task, fact):
    contexts = task["metadata"].get("material_context")
    if not isinstance(contexts, dict) or not fact.sources:
        return False
    sources = [contexts.get(ref.material_id) for ref in fact.sources]
    return all(isinstance(context, dict) and context.get("source_type") in ("design", "render") for context in sources)


def _placement(label, task, sop):
    carrier, connection = label["carrier"], label["connected"]
    facts = (carrier, connection)
    if carrier.status == "absent" or (carrier.observed and carrier.raw_value == "other"):
        return Check("2", FAIL, "标签没有合规载体", (carrier,))
    if not carrier.observed:
        return Check("2", UNKNOWN, "标签载体无法确认", (carrier,))
    if _only_design_sources(task, carrier):
        return Check("2", UNKNOWN, "仅在设计材料中辨认出标签载体，实拍中尚未确认", (carrier,))
    if carrier.raw_value == "outer_package":
        return Check("2", PASS, "标签位于外包装", (carrier,))

    mm = task["metadata"].get("package_longest_edge_mm")
    threshold = sop["small_package_threshold_mm"]
    known_size = type(mm) in (int, float) and (type(mm) is int or isfinite(mm)) and mm > 0
    if known_size and mm >= threshold:
        return Check("2", FAIL, f"申报最长边 {mm} mm 达到 {threshold} mm，附签不能替代外包装标签", (carrier,))
    if connection.observed and connection.raw_value is False:
        if _only_design_sources(task, connection):
            return Check("2", UNKNOWN, "仅有设计材料说明附签与包装的关系", facts)
        return Check("2", FAIL, "附签与当前实拍包装没有连接", (carrier, connection))
    if not known_size:
        return Check("2", UNKNOWN, "申报包装最长边缺失或无有效毫米数", facts)
    if not connection.observed or _only_design_sources(task, connection):
        return Check("2", UNKNOWN, "不能从实拍确认附签与当前包装的连接", facts)
    return Check("2", PASS, f"申报最长边 {mm} mm 小于 {threshold} mm，附签连接可见", facts)


def _label_checks(label, task, sop, declared):
    fields = {
        "model": ("标签型号与申报匹配", lambda value: None if declared is None else normalize_model(value) == declared),
        "material_number": ("标签编号格式", lambda value: re.fullmatch(sop["material_number_pattern"], normalize_text(value)) is not None),
    }
    return [_liveness(label, "5"), _placement(label, task, sop)] + [
        _check_field("1", label[field], *fields[field]) for field in sop["required_label_fields"]
    ]


def _dates(certificate, review_date):
    start, end = certificate["start_date"], certificate["end_date"]
    endpoints = (start, end)
    begin, finish = (parse_date(fact.raw_value) if fact.observed else None for fact in endpoints)
    if (any(fact.status == "absent" for fact in endpoints)
        or (start.observed and begin is None)
        or (end.observed and finish is None)):
        return Check("4", FAIL, "证明有效日期明确缺失或不合法", endpoints)
    if begin is not None and finish is not None and begin > finish:
        return Check("4", FAIL, "证明有效起始日晚于截止日", endpoints)
    if review_date is not None and ((begin and review_date < begin) or (finish and review_date > finish)):
        return Check("4", FAIL, "审核日已明确超出证明有效期", endpoints)
    if begin is None or finish is None or review_date is None:
        return Check("4", UNKNOWN, "证明日期或审核日不足以核对有效期", endpoints)
    return Check("4", PASS, "审核日处于证明的有效闭区间", endpoints)


def _certificate_checks(certificate, sop, declared, review_date):
    def covers(values):
        models = [normalize_model(value) for value in values if not re.search(r"[*?]", normalize_text(value))]
        return None if declared is None else declared in models

    checks = [_liveness(certificate, "5")]
    fields = {
        "material_number": ("证明材料编号存在", lambda value: bool(normalize_text(value))),
        "covered_models": ("证明覆盖申报的完整型号", covers),
    }
    for field in sop["required_certificate_fields"]:
        if field in fields:
            checks.append(_check_field("3", certificate[field], *fields[field]))
    checks.append(_dates(certificate, review_date))
    return checks


def _conflicts(labels, certificates, evidence):
    """查找重复标签编号冲突和同号证明有效期冲突。"""
    potential = []
    for records, fields, message in (
        (labels, ("material_number",), "同一包装的未作废标签存在不同材料编号"),
        (certificates, ("material_number", "start_date", "end_date"), "未作废的同号证明文件有效期不同"),
    ):
        for left, right in combinations(records, 2):
            a = [_value(left[field]) for field in fields]
            b = [_value(right[field]) for field in fields]
            paired_facts = tuple(item[field] for item in (left, right) for field in (*fields, "voided"))
            active = all(_liveness(record, "5").status == PASS for record in (left, right))
            if len(fields) == 1:
                different = a[0] is not None and b[0] is not None and a[0] != b[0]
                same_or_absent = a[0] == b[0] and a[0] is not None
            else:
                different = a[0] is not None and a[0] == b[0] and any(
                    x is not None and y is not None and x != y for x, y in zip(a[1:], b[1:]))
                same_or_absent = (a[0] is not None and b[0] is not None and a[0] != b[0]) or (
                    a[1:] == b[1:] and None not in a[1:])
            if different and active:
                return Check("5", CONFLICT, message, paired_facts)
            if not same_or_absent and not any(
                record["material_number"].status == "absent" for record in (left, right)
            ):
                potential.extend(paired_facts)
    for scan in (evidence.label_scan, evidence.certificate_scan):
        if scan.status != "absent" and scan.raw_value is not True:
            potential.append(scan)
    if potential:
        return Check("5", UNKNOWN, "材料范围或重复记录的读数不足以排除冲突", tuple(potential))
    return Check("5", PASS, "未发现规则定义的材料冲突", (evidence.label_scan, evidence.certificate_scan))


def _matching(left, right):
    number_a, number_b = left["material_number"], right["material_number"]
    values = (_value(number_a), _value(number_b))
    if None in values:
        return Check("3", UNKNOWN, "包装与证明的编号无法完整比对", (number_a, number_b))
    if values[0] != values[1]:
        return Check("3", FAIL, "包装或合规附签的材料编号与证明不一致", (number_a, number_b))
    return Check("3", PASS, "包装或合规附签的编号与证明一致", (number_a, number_b))


def _sourced_photos(evidence, task):
    photo = evidence.package_photo
    if photo.observed and photo.raw_value is True and _only_design_sources(task, photo):
        return Check("0", FAIL, "作为包装实拍引用的来源均为设计稿或渲染图", (replace(photo, raw_value=False),))
    return _check_field("0", photo, "包装实拍提交要求", bool)


def decide_b001(task, sop, evidence=None):
    """组合适用性、材料关系和条款检查，返回结果及取证轨迹。"""
    applies, rationale = applicability(task, sop)
    if applies != "applicable":
        result = {"applicability": applies, "label": "pass" if applies == "not_applicable" else "ambiguous",
                  "reason_code": "rule_not_applicable" if applies == "not_applicable" else "applicability_unknown",
                  "reason": rationale, "evidence": [], "execution_status": "completed"}
        return result, [{"clause_id": "0", "result": applies, "detail": rationale,
                         "rule_quote": sop["source_quotes"]["0"], "evidence": []}]

    if evidence is None:
        raise ValueError("b001_missing_evidence")
    declared = task["metadata"].get("declared_model")
    declared = (normalize_model(declared) or None) if isinstance(declared, str) else None
    review_date = parse_date(task["review_date"])
    labels = [item for item in evidence.labels if _potentially_active(item)]
    certificates = [item for item in evidence.certificates if _potentially_active(item)]

    applicability_check = Check("0", PASS, rationale)
    conflict = _conflicts(labels, certificates, evidence)
    if conflict.status == CONFLICT:
        checks = [applicability_check, conflict]
        return _decision(task, sop, checks, [conflict])

    label_checks = [(label, _label_checks(label, task, sop, declared)) for label in labels]
    document_checks = [(doc, _certificate_checks(doc, sop, declared, review_date)) for doc in certificates]

    def candidate(checks):
        return replace(_all(checks), facts=tuple(fact for check in checks for fact in check.facts))

    label_candidates = [(label, candidate(checks)) for label, checks in label_checks]
    doc_candidates = [(doc, candidate(checks)) for doc, checks in document_checks]
    # 编号可单独证明不匹配，即使另一项（例如日期）还未知。
    matches, pairs = [], []
    # 只有同一组候选同时满足两侧条款及编号匹配，才允许通过。
    for (label, label_check), (doc, doc_check) in product(label_candidates, doc_candidates):
        if label_check.status != FAIL and doc_check.status != FAIL:
            match = _matching(label, doc)
            matches.append(match)
            pairs.append(candidate((label_check, doc_check, match)))

    photo_check = _sourced_photos(evidence, task)
    label_check = _any("2", [item for _, item in label_candidates], evidence.label_scan, "同标签")
    certificate_check = _any("3", [item for _, item in doc_candidates], evidence.certificate_scan, "关联证明")
    required = [conflict, photo_check, label_check, certificate_check]
    if pairs:
        pair_check = _any("3", pairs, evidence.certificate_scan, "包装与证明配对")
        if pair_check.status == FAIL and evidence.label_scan.status != "absent" and evidence.label_scan.raw_value is not True:
            pair_check = Check("3", UNKNOWN, "包装标签检查范围不完整，尚不能确定所有配对均不一致",
                               (evidence.label_scan, *pair_check.facts))
        required.append(pair_check)
    checks = [applicability_check, *required]
    for _, record_checks in (*label_checks, *document_checks):
        checks.extend(record_checks)
    checks.extend(matches)
    for record in (*evidence.labels, *evidence.certificates):
        if not _potentially_active(record):
            checks.append(Check("5", "excluded", "已标注作废，排除该记录", (record["voided"],)))
    return _decision(task, sop, checks, required)


def _decision(task, sop, checks, required):
    primary = min(required, key=lambda check: sop["decision_order"].index(check.status))
    decisive = [check for check in required if check.status == primary.status]
    refs = [ref for check in decisive for ref in check.evidence()]
    if not refs and task["materials"]:
        refs = [ref for check in checks for ref in check.evidence()]
    if not refs and task["materials"]:
        first = task["materials"][0]
        refs = [{"material_id": first["material_id"], "page_index": first["page_index"],
                 "fact": "已提交此页，提取结果未能定位足以核验的字段"}]
    unique = {(ref["material_id"], ref["page_index"], tuple(ref.get("bbox", ())), ref["fact"]): ref for ref in refs}
    label = {PASS: "pass", FAIL: "reject", UNKNOWN: "ambiguous", CONFLICT: "ambiguous"}[primary.status]
    trace = [{"clause_id": check.clause, "result": check.status, "detail": check.detail,
              "rule_quote": sop["source_quotes"][check.clause], "evidence": check.evidence()} for check in checks]
    prefix = f"B001 {sop['rule_version']}"
    clause_name = "任务要求" if primary.clause == "0" else f"第 {primary.clause} 项"
    reason = (f"{prefix}：包装实拍、标签、证明及有效期均满足要求" if label == "pass"
              else f"{prefix} {clause_name}：{primary.detail}")
    return {
        "execution_status": "completed", "label": label, "applicability": "applicable",
        "reason": reason,
        "reason_code": {PASS: "b001_satisfied", FAIL: "b001_requirement_violation", UNKNOWN: "b001_insufficient_evidence",
                        CONFLICT: "b001_material_conflict"}[primary.status],
        "evidence": list(unique.values())[:1000],
    }, trace
