"""在 Agent 与比赛公开输入输出协议之间做转换。

load_official_tool 从官方资料包加载契约和哈希工具，供 CLI 和工作流校验。
decode_audit 解析直接审核的模型回复，把材料序号回填成真实材料 ID 和源页码。
write_json 用于单份配置或报告。write_rows 用临时文件写 JSONL，提交时保护已有路径。
比赛的输入、输出、材料引用或文件写入格式变动时查这里。
"""

import importlib.util
import json
import os
import tempfile
from pathlib import Path


def load_official_tool(directory, name):
    path = Path(directory) / f"{name}.py"
    if not path.is_file():
        raise FileNotFoundError(f"未找到官方校验工具 {path}")
    spec = importlib.util.spec_from_file_location(f"o2_official_{name}", path)
    module = importlib.util.module_from_spec(spec)
    source = spec.loader.get_source(spec.name)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_rows(path, rows):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def decode_audit(reply, materials, contracts, *, allow_fallback=False):
    """将模型的材料索引直接映射为官方 JSONL 所需的引用结构。"""
    result = contracts.strict_loads(reply)
    if not isinstance(result, dict):
        raise ValueError("audit_result_not_object")
    if allow_fallback and len(result) == 1 and result.get("need_image") is True:
        return None
    if result.get("label") not in contracts.LABELS:
        raise ValueError("invalid_audit_label")
    if result.get("applicability") not in contracts.APPLICABILITY:
        raise ValueError("invalid_audit_applicability")
    reason = result.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("invalid_audit_reason")
    if not isinstance(result.get("evidence"), list):
        raise ValueError("invalid_audit_evidence")

    references = []
    for item in result["evidence"]:
        if not isinstance(item, dict):
            raise ValueError("invalid_evidence_item")
        index, fact = item.get("page"), item.get("fact")
        if type(index) is not int or not 1 <= index <= len(materials):
            raise ValueError("invalid_evidence_page_index")
        if not isinstance(fact, str) or not fact.strip():
            raise ValueError("invalid_evidence_fact")
        page = materials[index - 1]
        references.append({"material_id": page["material_id"], "page_index": page["page_index"],
                           "fact": " ".join(fact.split())})
    return {"label": result["label"], "applicability": result["applicability"],
            "reason": " ".join(reason.split()), "evidence": references}


def decision_fields(decision):
    """将内部结论转成官方预测字段。条款检查在独立轨迹中保存。"""
    evidence = []
    for entry in decision.evidence:
        row = {"material_id": entry.material_id, "page_index": entry.page_index, "fact": entry.fact}
        if entry.bbox is not None:
            row["bbox"] = list(entry.bbox)
        if entry.rule_quote is not None:
            row["rule_quote"] = entry.rule_quote
        evidence.append(row)
    fields = {"execution_status": decision.execution_status, "label": decision.label,
              "applicability": decision.applicability, "reason_code": decision.reason_code,
              "reason": decision.reason, "evidence": evidence}
    if decision.error_code is not None:
        fields["error_code"] = decision.error_code
    return fields
