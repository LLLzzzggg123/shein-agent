"""单条商品任务从规则与材料到协议结果的审核流程。"""

import base64
import json
import time
import uuid
from pathlib import Path

from .prompts import audit_prompt
from .protocol import decode_audit


def image_materials(task, inputdir):
    images = []
    for material in task["materials"]:
        path = inputdir
        for part in Path(material["relative_path"]).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("symbolic_material_path")
        if not path.resolve().is_relative_to(inputdir.resolve()):
            raise ValueError("unsafe_material_path")
        media_type = material["media_type"]
        if media_type not in ("image/png", "image/jpeg"):
            raise ValueError("unsupported_image_type")
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        images.append(f"data:{media_type};base64,{encoded}")
    return images


class AuditPipeline:
    def __init__(self, policy, memory, client, contracts, events, traces, *, routing="conservative"):
        self.policy = policy
        self.memory = memory
        self.client = client
        self.contracts = contracts
        self.events = events
        self.traces = traces
        self.routing = routing

    def audit(self, task, inputdir):
        started = time.monotonic()
        output = {key: task[key] for key in ("audit_unit_id", "rule_id", "rule_version")}
        output.update(artifact_version=self.policy["artifact_version"], trace_id=uuid.uuid4().hex,
                      latency_ms=0, cost_units=None)
        try:
            result = self._audit(task, inputdir, output)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            message = str(error).strip()[:200] or type(error).__name__
            result = {"execution_status": "error", "label": None, "applicability": None,
                      "reason_code": "execution_error", "reason": message, "error_code": message, "evidence": []}
        return output | result | {"latency_ms": (time.monotonic() - started) * 1000}

    def _audit(self, task, inputdir, output):
        uid = task["audit_unit_id"]
        rule = f"{task['rule_id']}@{task['rule_version']}"
        rule_text = self.policy["rules"][rule]
        images = image_materials(task, inputdir)
        if self.routing != "image":
            plan = self._rule_plan(task, rule, rule_text)
            if plan and images and (plan["route"] == "ocr" or
                                    (plan["route"] == "conditional" and self.routing == "hybrid")):
                result = self._audit_ocr(task, output, plan, images)
                if result is not None:
                    return result
            elif plan and plan["route"] == "conditional" and self.routing == "conservative":
                self.events.append({"audit_unit_id": uid, "stage": "routing_choice", "choice": "conditional_image"})

        feedback = None
        for attempt in (1, 2):
            instructions = self.policy["prompts"]["image"]
            content = [{"type": "text", "text": audit_prompt(self.policy, task, instructions, feedback=feedback)}]
            for index, (material, uri) in enumerate(zip(task["materials"], images), 1):
                content.extend([
                    {"type": "text", "text": f"【材料索引 page={index}】源页={material['page_index']}，"
                                             f"材料编号={material['material_id']}，用途={material['role']}"},
                    {"type": "image_url", "image_url": {"url": uri}},
                ])
            reply = self.client.chat(content, model=self.policy["model"], uid=uid, stage="image_audit", json_format=True)
            self._trace(output, "image_audit", attempt, reply)
            try:
                return self._review_result(reply, task, output)
            except ValueError as error:
                if attempt == 2:
                    raise
                feedback = str(error)

    def _rule_plan(self, task, rule, rule_text):
        uid = task["audit_unit_id"]
        event = {"audit_unit_id": uid, "stage": "rule_memory", "rule": rule}
        if "rule_plans" in self.policy:
            plan = self.policy["rule_plans"].get(rule)
            event["outcome"] = "compiled" if plan else "fallback"
            if not plan:
                event["detail"] = self.policy.get("rule_plan_failures", {}).get(rule, "no_compiled_plan")
        else:
            model = self.policy["model"]
            try:
                plan, hit = self.memory.get_or_analyze(
                    rule_id=task["rule_id"], version=task["rule_version"], rule_text=rule_text,
                    general=self.policy["general"], supplement=self.policy["supplement"], model=model,
                    analyze=lambda values: self.client.analyze_rule(values, model, uid),
                    rule_prompt=self.policy["prompts"]["rule_analysis"],
                )
                event["outcome"] = "hit" if hit else "miss"
            except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
                plan = None
                event.update(outcome="fallback", error=type(error).__name__, detail=str(error)[:200])
        if plan:
            event["planned_route"] = plan["route"]
        self.events.append(event)
        return plan

    def _audit_ocr(self, task, output, plan, images):
        uid = task["audit_unit_id"]
        try:
            pages = [{"page": index, "role": material["role"], "source_page": material["page_index"],
                      "words": self.client.read_image(uri, uid)}
                     for index, (material, uri) in enumerate(zip(task["materials"], images), 1)]
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            self.events.append({"audit_unit_id": uid, "stage": "route", "fallback": "ocr_failed",
                                "error": type(error).__name__})
            return None
        if not all(page["words"] for page in pages):
            self.events.append({"audit_unit_id": uid, "stage": "route", "fallback": "empty_ocr"})
            return None

        try:
            context = json.dumps({"plan": plan, "pages": pages}, ensure_ascii=False)
            prompt = audit_prompt(self.policy, task, self.policy["prompts"]["ocr_audit"])
            reply = self.client.chat(prompt + "【OCR 证据】\n" + context, model=self.policy["model"], uid=uid,
                                     stage="ocr_audit", json_format=True)
            self._trace(output, "ocr_audit", 1, reply)
            result = self._review_result(reply, task, output, allow_fallback=True)
            if result is None:
                reason = "model_needs_image"
            elif result["label"] == "ambiguous" and result["applicability"] == "applicable":
                reason = "ocr_applicable_ambiguous"
            else:
                return result
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            reason = "ocr_audit_failed"
            self.events.append({"audit_unit_id": uid, "stage": "route", "fallback": reason,
                                "detail": str(error)[:200]})
            return None
        self.events.append({"audit_unit_id": uid, "stage": "route", "fallback": reason})
        return None

    def _review_result(self, reply, task, output, *, allow_fallback=False):
        result = decode_audit(reply, task["materials"], self.contracts, allow_fallback=allow_fallback)
        if result is None:
            return None
        result.update(execution_status="completed", reason_code=(
            "rule_not_applicable" if result["applicability"] == "not_applicable" else "model_review"))
        errors = self.contracts.prediction_errors(output | result, task, self.policy["artifact_version"])
        if errors:
            raise ValueError(", ".join(errors))
        return result

    def _trace(self, output, stage, attempt, reply):
        self.traces.append({"audit_unit_id": output["audit_unit_id"], "trace_id": output["trace_id"],
                            "stage": stage, "attempt": attempt, "response": reply})
