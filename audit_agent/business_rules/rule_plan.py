"""校验模型解读生成的取证与分流计划，供规则解读和缓存共用。"""

def _nonempty(value, limit):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def validate_plan(plan):
    """将模型输出收敛到缓存约定的字段，拒绝不完整或自相矛盾的计划。"""
    if not isinstance(plan, dict) or plan.get("route") not in ("image", "ocr", "conditional"):
        raise ValueError("无效的规则分流类型")
    keywords = plan.get("keywords")
    if not isinstance(keywords, list) or len(keywords) > 40 or not all(_nonempty(k, 120) for k in keywords):
        raise ValueError("无效的关键词列表")
    evidence = plan.get("evidence")
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 30:
        raise ValueError("缺少有效的证据要求")
    clean_evidence = []
    for item in evidence:
        if (
            not isinstance(item, dict)
            or not _nonempty(item.get("fact"), 500)
            or not _nonempty(item.get("source"), 250)
            or item.get("kind") not in ("text", "visual", "metadata")
        ):
            raise ValueError("证据要求结构无效")
        clean_evidence.append({key: item[key].strip() for key in ("fact", "source", "kind")})
    if plan["route"] == "ocr" and any(item["kind"] == "visual" for item in clean_evidence):
        raise ValueError("纯文字路径仍要求视觉证据")
    if not _nonempty(plan.get("fallback"), 500):
        raise ValueError("缺少回退条件")
    return {
        "route": plan["route"],
        "keywords": [k.strip() for k in keywords],
        "evidence": clean_evidence,
        "fallback": plan["fallback"].strip(),
    }
