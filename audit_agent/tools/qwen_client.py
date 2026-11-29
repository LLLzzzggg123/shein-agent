"""将模型、规则解读和 OCR 调用转换为千问 HTTP 请求。

chat 处理多模态对话及 JSON 输出要求，analyze_rule 提炼并校验规则解读计划。
read_image 调用 OCR 并返回原始文字行与定位数据。post 负责发请求、处理网关错误和记录用量。
事件保留模型、阶段、接口延迟、网关 usage 和错误。写入日志的接口地址会去除用户信息和查询参数。
更换千问网关地址、模型请求参数或 OCR 接口适配时查看本文件。
"""

import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from ..agents.prompts import OCR_TRANSCRIPTION_PROMPT, RULE_ANALYSIS_PROMPT
from ..agents.rule_interpreter import RuleInterpreter


class QwenClient:
    """区分规则分析、OCR 和审核调用，分别记录用量。"""

    def __init__(self, api_key, events, *, ocr_prompt=OCR_TRANSCRIPTION_PROMPT,
                 rule_prompt=RULE_ANALYSIS_PROMPT):
        self.api_key = api_key
        self.events = events
        self.ocr_prompt = ocr_prompt
        self.rule_prompt = rule_prompt
        self.chat_url = os.environ.get(
            "OPENAI_BASE_URL", "https://maas.qianwenaiapi.com/compatible-mode/v1"
        ).rstrip("/") + "/chat/completions"
        self.ocr_url = os.environ.get(
            "QWEN_OCR_BASE_URL", "https://maas.qianwenaiapi.com/api/v1"
        ).rstrip("/") + "/services/aigc/multimodal-generation/generation"

    def post(self, url, payload, *, uid, stage, timeout):
        """发送一个 HTTP 请求，并将耗时、错误和用量记入调用事件。"""
        event = {"audit_unit_id": uid, "stage": stage, "model": payload["model"]}
        self.events.append(event)
        if not self.api_key:
            event["error"] = "missing_api_key"
            raise RuntimeError(event["error"])
        parts = urlsplit(url)
        endpoint = urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
        event.update(kind="api_call", endpoint=endpoint)
        started = time.monotonic()
        try:
            request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + self.api_key,
            })
            with urlopen(request, timeout=timeout) as response:
                result = json.load(response)
            if not isinstance(result, dict) or "code" in result or "error" in result:
                raise RuntimeError("unexpected_api_response")
        except HTTPError as error:
            event["error"] = f"http_{error.code}"
            raise RuntimeError(event["error"]) from None
        except (OSError, ValueError, RuntimeError) as error:
            event["error"] = type(error).__name__
            raise
        finally:
            event["latency_ms"] = (time.monotonic() - started) * 1000
        usage = result.get("usage")
        if usage is None and isinstance(result.get("output"), dict):
            usage = result["output"].get("usage")
        event["usage"] = usage
        return result

    def chat(self, content, *, model, uid, stage, json_format=False):
        payload = {
            "model": model, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "enable_thinking": False, "max_tokens": 4096,
        }
        if json_format:
            payload["response_format"] = {"type": "json_object"}
        result = self.post(self.chat_url, payload, uid=uid, stage=stage, timeout=300)
        try:
            reply = result["choices"][0]["message"]["content"]
        except (IndexError, KeyError, TypeError) as error:
            raise ValueError("invalid_chat_response") from error
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError("empty_chat_response")
        return reply

    def analyze_rule(self, rule, model, uid):
        return RuleInterpreter(self.chat, self.rule_prompt).interpret(rule, model, uid)

    def read_image(self, uri, uid):
        payload = {
            "model": "qwen3.5-ocr",
            "input": {"messages": [{"role": "user", "content": [
                {"image": uri}, {"text": self.ocr_prompt},
            ]}]},
            "parameters": {"ocr_options": {"task": "advanced_recognition"}},
        }
        result = self.post(self.ocr_url, payload, uid=uid, stage="ocr", timeout=90)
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
