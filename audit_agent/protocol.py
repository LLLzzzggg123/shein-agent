"""用官方只读校验器检查输入、输出和产物摘要。"""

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
