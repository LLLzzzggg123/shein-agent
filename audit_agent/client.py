"""千问对话和 OCR 的 HTTP 接口。"""

import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .prompts import OCR_TRANSCRIPTION_PROMPT
from .rules import RULE_ANALYSIS_PROMPT, validate_plan


class QwenClient:
    """区分规则分析、OCR 和审核调用，并记录 token、缓存与延迟。"""

    def __init__(self, api_key, events, *, meter=None, ocr_prompt=OCR_TRANSCRIPTION_PROMPT,
                 rule_prompt=RULE_ANALYSIS_PROMPT):
        self.api_key = api_key
        self.events = events
        self.meter = meter
        self.ocr_prompt = ocr_prompt
        self.rule_prompt = rule_prompt
        self.chat_url = os.environ.get(
            "OPENAI_BASE_URL", "https://maas.qianwenaiapi.com/compatible-mode/v1"
        ).rstrip("/") + "/chat/completions"
        self.ocr_url = os.environ.get(
            "QWEN_OCR_BASE_URL", "https://maas.qianwenaiapi.com/api/v1"
        ).rstrip("/") + "/services/aigc/multimodal-generation/generation"

    def _record_usage(self, *, uid, stage, model, endpoint, usage, latency_ms, error):
        if self.meter is None:
            return
        self.meter.record(audit_unit_id=uid, stage=stage, model=model, endpoint=endpoint,
                          usage=usage, latency_ms=latency_ms, error=error)

    def post(self, url, payload, *, uid, stage, endpoint, timeout):
        event = {"audit_unit_id": uid, "stage": stage, "model": payload["model"]}
        self.events.append(event)
        started = time.monotonic()
        request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + self.api_key,
        })
        try:
            with urlopen(request, timeout=timeout) as response:
                result = json.load(response)
            if not isinstance(result, dict) or "code" in result or "error" in result:
                raise RuntimeError("unexpected_api_response")
        except HTTPError as error:
            latency_ms = (time.monotonic() - started) * 1000
            event["error"] = f"http_{error.code}"
            event["latency_ms"] = latency_ms
            self._record_usage(uid=uid, stage=stage, model=payload["model"], endpoint=endpoint,
                               usage=None, latency_ms=latency_ms, error=event["error"])
            raise RuntimeError(event["error"]) from None
        except (OSError, ValueError, RuntimeError) as error:
            latency_ms = (time.monotonic() - started) * 1000
            event["error"] = (str(error).strip() or type(error).__name__)[:200]
            event["latency_ms"] = latency_ms
            self._record_usage(uid=uid, stage=stage, model=payload["model"], endpoint=endpoint,
                               usage=None, latency_ms=latency_ms, error=event["error"])
            raise
        latency_ms = (time.monotonic() - started) * 1000
        usage = result.get("usage")
        if usage is None and isinstance(result.get("output"), dict):
            usage = result["output"].get("usage")
        event["usage"] = usage
        event["latency_ms"] = latency_ms
        self._record_usage(uid=uid, stage=stage, model=payload["model"], endpoint=endpoint,
                           usage=usage, latency_ms=latency_ms, error=None)
        return result

    def chat(self, content, *, model, uid, stage, json_format=False):
        payload = {
            "model": model, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "enable_thinking": False, "max_tokens": 4096,
        }
        if json_format:
            payload["response_format"] = {"type": "json_object"}
        result = self.post(self.chat_url, payload, uid=uid, stage=stage, endpoint="chat", timeout=300)
        try:
            reply = result["choices"][0]["message"]["content"]
        except (IndexError, KeyError, TypeError) as error:
            raise ValueError("invalid_chat_response") from error
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError("empty_chat_response")
        return reply

    def analyze_rule(self, rule, model, uid):
        prompt = self.rule_prompt + "\n" + json.dumps(rule, ensure_ascii=False)
        for attempt in range(2):
            reply = self.chat(prompt, model=model, uid=uid, stage="rule_analysis", json_format=True)
            try:
                return validate_plan(json.loads(reply))
            except ValueError as error:
                if attempt:
                    raise
                prompt += (f"\n上次结构校验失败（{error}）。重新独立输出完整 JSON。每项证据必须分别写"
                           " fact、source、kind，kind 只填一个允许的字面值。")

    def read_image(self, uri, uid):
        payload = {
            "model": "qwen3.5-ocr",
            "input": {"messages": [{"role": "user", "content": [
                {"image": uri}, {"text": self.ocr_prompt},
            ]}]},
            "parameters": {"ocr_options": {"task": "advanced_recognition"}},
        }
        result = self.post(self.ocr_url, payload, uid=uid, stage="ocr", endpoint="ocr", timeout=90)
        try:
            content = result["output"]["choices"][0]["message"]["content"]
        except (IndexError, KeyError, TypeError) as error:
            raise ValueError("invalid_ocr_content") from error
        if not isinstance(content, list):
            raise ValueError("invalid_ocr_content")
        words = []
        for part in content:
            if not isinstance(part, dict) or not isinstance(part.get("ocr_result"), dict):
                continue
            lines = part["ocr_result"].get("words_info", [])
            if not isinstance(lines, list):
                raise ValueError("invalid_ocr_lines")
            for word in lines:
                if isinstance(word, dict) and isinstance(word.get("text"), str) and word["text"].strip():
                    words.append({key: word[key] for key in ("text", "location", "rotate_rect") if key in word})
        return words
