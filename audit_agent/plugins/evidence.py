"""证据插件，检查源页以及可与参考原文和标注框直接核对的内容。"""

from collections import defaultdict

from ..business_rules.comparisons import normalize_text
from .base import PluginSpec


def _reference_pages(reference):
    pages = defaultdict(list)
    for evidence in reference.get("evidence", []):
        key = (evidence["material_id"], evidence["page_index"])
        for fact in evidence.get("visible_facts", []):
            if fact.get("readable") is True and isinstance(fact.get("text"), str) and fact["text"].strip():
                pages[key].append((normalize_text(fact["text"]), fact.get("bbox")))
        if isinstance(evidence.get("fact"), str) and evidence["fact"].strip():
            pages[key].append((normalize_text(evidence["fact"]), evidence.get("bbox")))
    return pages


def _match_citation(citation, reference, iou, bbox_ok):
    key = (citation["material_id"], citation["page_index"])
    text = normalize_text(citation["fact"])
    candidates = reference.get(key, ())
    matches = [bbox for visible, bbox in candidates if visible == text]
    has_boxes = bbox_ok(citation.get("bbox")) and any(bbox_ok(bbox) for _, bbox in candidates)
    return {
        "material_id": key[0], "page_index": key[1], "text_assessable": bool(candidates),
        "exact_text_match": bool(matches) if candidates else None,
        "matching_region": any(iou(citation["bbox"], bbox) >= 0.5 for bbox in matches if bbox_ok(bbox))
        if has_boxes else None,
    }


def evaluate(inputs, outputs, references, context):
    from contracts import bbox_ok, iou, prediction_errors
    from quality import index_inputs

    tasks = index_inputs(inputs)
    reference_by_id = {}
    for row in references:
        uid = row["audit_unit_id"]
        if uid not in tasks or uid in reference_by_id:
            raise ValueError("证据参考与任务不匹配或任务重复")
        if (row.get("rule_id"), row.get("rule_version")) != (tasks[uid]["rule_id"], tasks[uid]["rule_version"]):
            raise ValueError("证据参考的规则版本与任务不同")
        reference_by_id[uid] = _reference_pages(row)

    groups = defaultdict(list)
    outside = 0
    for row in outputs:
        uid = row.get("audit_unit_id") if isinstance(row, dict) else None
        if not isinstance(uid, str) or uid not in tasks:
            outside += 1
            continue
        groups[uid].append(row)
    diagnostics = []
    for uid, task in tasks.items():
        rows = groups.get(uid, ())
        if len(rows) == 1:
            issues = prediction_errors(rows[0], task)
            if not issues and rows[0]["execution_status"] == "error":
                issues = ["execution_error"]
        else:
            issues = ["duplicate_output" if rows else "missing_output"]
        matches = []
        if not issues:
            matches = [_match_citation(citation, reference_by_id.get(uid, {}), iou, bbox_ok)
                       for citation in rows[0]["evidence"]]
        diagnostics.append({"audit_unit_id": uid, "issues": issues, "citations": matches})

    citations = [citation for unit in diagnostics for citation in unit["citations"]]
    assessed = sum(citation["text_assessable"] for citation in citations)
    confirmed = sum(citation["exact_text_match"] is True for citation in citations)
    metrics = {"valid_structure_count": sum(not unit["issues"] for unit in diagnostics),
               "extra_or_unidentified_outputs": outside, "citations": len(citations),
               "text_assessable_citations": assessed, "exact_text_matches": confirmed,
               "exact_text_match_rate": confirmed / assessed if assessed else None,
               "region_assessable_citations": sum(citation["matching_region"] is not None for citation in citations),
               "matching_regions": sum(citation["matching_region"] is True for citation in citations)}
    spec = PluginSpec(context["plugin_id"], "audit_agent.plugins.evidence:evaluate", context["plugin_version"])
    return spec.report(metrics, diagnostics) | {
        "limitation": "内容指标仅统计参考原文的精确匹配及可核对的区域。自由表述、形状推断与证据充分性需另行复核。"
    }
