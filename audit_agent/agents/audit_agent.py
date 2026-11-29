"""直接审核的模型任务。工作流负责策略选择和 OCR 回退。"""

import json

from ..business_rules.decision import Decision
from ..contracts.official_protocol import decode_audit
from ..tools.image_loader import with_images
from .prompts import audit_prompt


class AuditAgent:
    def ask_image(self, run, images, attempt, feedback):
        prompt = audit_prompt(run.policy, run.task, run.policy.prompts.image, feedback=feedback)
        return run.chat(with_images(prompt, run.materials, images), stage="image_audit", attempt=attempt)

    def ask_ocr(self, run, plan, pages):
        context = json.dumps({"plan": plan, "pages": pages}, ensure_ascii=False)
        prompt = audit_prompt(run.policy, run.task, run.policy.prompts.ocr_audit)
        return run.chat(prompt + "【OCR 证据】\n" + context, stage="ocr_audit", attempt=1)

    def decode(self, run, reply, *, allow_fallback=False):
        result = decode_audit(reply, run.materials, run.contracts, allow_fallback=allow_fallback)
        if result is None:
            return None
        reason = "rule_not_applicable" if result["applicability"] == "not_applicable" else "model_review"
        return Decision.completed(reason_code=reason, **result)
