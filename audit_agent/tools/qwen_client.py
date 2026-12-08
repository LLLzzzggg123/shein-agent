"""将模型、规则解读和 OCR 调用转换为千问 HTTP 请求。

chat 处理多模态对话及 JSON 输出要求，analyze_rule 提炼并校验规则解读计划。
read_image 调用 OCR 并返回原始文字行与定位数据。post 负责发请求、处理网关错误和记录用量。
事件保留模型、阶段、接口延迟、网关 usage 和错误。写入日志的接口地址会去除用户信息和查询参数。
更换千问网关地址、模型请求参数或 OCR 接口适配时查看本文件。
"""

import json
import os
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from ..agents.prompts import OCR_TRANSCRIPTION_PROMPT, RULE_ANALYSIS_PROMPT
from ..agents.rule_interpreter import RuleInterpreter
from ..config import ocr_model
from .key_pool import mask_key


RATE_LIMIT_CODES = {"http_429", "rate_limited"}
AUTH_CODES = {"http_401", "http_403"}
POOL_ERROR_MESSAGES = {
    "api_keys_invalid": "可用槽位的密钥均未通过验证，请检查密钥是否有效、是否有模型权限。",
    "api_pool_rate_limited": "网关触发了请求限制，请稍后重试或检查槽位和模型额度。",
}


class APIRequestError(RuntimeError):
    def __init__(self, code, message=None):
        super().__init__(message or POOL_ERROR_MESSAGES.get(code, code))
        self.code = code


def _gateway_error(result):
    if not isinstance(result, dict):
        return None
    detail = result.get("error")
    codes = [result.get("code"), detail.get("code"), detail.get("type")] if isinstance(detail, dict) else [
        result.get("code"), detail,
    ]
    for code in codes:
        if not isinstance(code, (str, int)):
            continue
        normalized = re.sub(r"[^a-z0-9]", "", str(code).lower())
        if normalized in {"429", "insufficientquota", "quotaexceeded", "requestlimitexceeded"} or (
            normalized.startswith(("throttling", "ratelimit", "requestratelimit", "toomanyrequests"))
        ):
            return "rate_limited"
        if normalized in {"401", "invalidapikey", "authenticationerror", "unauthorized"}:
            return "http_401"
        if normalized in {"403", "accessdenied", "forbidden", "permissiondenied"}:
            return "http_403"
    return None


class QwenClient:
    """区分规则分析、OCR 和审核调用，分别记录用量。"""

    def __init__(self, api_key, events, *, ocr_prompt=OCR_TRANSCRIPTION_PROMPT,
                 rule_prompt=RULE_ANALYSIS_PROMPT, key_pool=None, key_slot=None):
        self.api_key = api_key
        self.events = events
        self.ocr_prompt = ocr_prompt
        self.rule_prompt = rule_prompt
        self.key_pool = key_pool
        self.key_slot = key_slot
        self.chat_url = os.environ.get(
            "OPENAI_BASE_URL", "https://maas.qianwenaiapi.com/compatible-mode/v1"
        ).rstrip("/") + "/chat/completions"
        self.ocr_url = os.environ.get(
            "QWEN_OCR_BASE_URL", "https://maas.qianwenaiapi.com/api/v1"
        ).rstrip("/") + "/services/aigc/multimodal-generation/generation"

    def post(self, url, payload, *, uid, stage, timeout):
        """Send one logical call, using each eligible credential at most once."""
        event = {"audit_unit_id": uid, "stage": stage, "model": payload["model"]}
        if self.key_pool is None:
            if not self.api_key:
                self.events.append(event | {"error": "missing_api_key"})
                raise APIRequestError("missing_api_key")
            return self._post_once(url, payload, event, self.api_key, 1, timeout, (self.api_key,))

        initial_keys, remaining = self.key_pool.targets(self.key_slot)
        attempted = set()
        failures = set()
        while len(attempted) < len(initial_keys):
            queued_at = time.monotonic()
            try:
                lease = self.key_pool.acquire(attempted, remaining, slot=self.key_slot)
            except TimeoutError as error:
                self.events.append(event | {"error": "key_queue_timeout"})
                raise APIRequestError("key_queue_timeout", str(error)) from None
            if lease is None:
                break
            remaining = max(0, remaining - (time.monotonic() - queued_at))
            attempted.add(lease.key)
            active_keys, _ = self.key_pool.targets()
            code, succeeded = None, False
            try:
                result = self._post_once(url, payload, event.copy(), lease.key, lease.slot, timeout,
                                         initial_keys | active_keys | attempted, classify=lease.pooled)
                succeeded = True
                return result
            except APIRequestError as error:
                code = error.code
                if not lease.pooled or self.key_slot is not None or code not in RATE_LIMIT_CODES | AUTH_CODES:
                    raise
                failures.add(code)
            finally:
                self.key_pool.release(lease, rate_limited=code in RATE_LIMIT_CODES,
                                      http_429=code == "http_429", succeeded=succeeded,
                                      auth_failed=code in AUTH_CODES)

        if failures:
            raise APIRequestError("api_pool_rate_limited" if failures & RATE_LIMIT_CODES else "api_keys_invalid")
        self.events.append(event | {"error": "missing_api_key"})
        raise APIRequestError("missing_api_key", "没有可以使用的 API 密钥，请检查槽位配置。")

    def _post_once(self, url, payload, event, key, slot, timeout, known_keys, *, classify=False):
        """Record one HTTP attempt using only safe metadata."""
        event["key_slot"] = {"number": slot, "mask": mask_key(key)}
        self.events.append(event)
        started = time.monotonic()
        try:
            parts = urlsplit(url)
            endpoint = urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))
            for known_key in known_keys:
                endpoint = endpoint.replace(known_key, "***")
            event.update(kind="api_call", endpoint=endpoint)
            request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
            })
            with urlopen(request, timeout=timeout) as response:
                event["endpoint_reached"] = True
                result = json.load(response)
        except HTTPError as error:
            event["endpoint_reached"] = True
            code = f"http_{error.code}"
            try:
                if classify and code not in RATE_LIMIT_CODES | AUTH_CODES:
                    try:
                        code = _gateway_error(json.loads(error.read(8192))) or code
                    except (AttributeError, OSError, ValueError, HTTPException):
                        pass
            finally:
                if getattr(error, "fp", None) is not None:
                    try:
                        error.close()
                    except (AttributeError, OSError, KeyError):
                        pass
            event["error"] = code
            raise APIRequestError(code) from None
        except (OSError, ValueError, HTTPException):
            event["error"] = "invalid_api_response" if event.get("endpoint_reached") else "endpoint_unavailable"
            raise APIRequestError(event["error"]) from None
        except RuntimeError:
            event["error"] = "api_request_failed"
            raise APIRequestError(event["error"]) from None
        finally:
            event["latency_ms"] = (time.monotonic() - started) * 1000
        if not isinstance(result, dict) or "code" in result or "error" in result:
            event["error"] = (classify and _gateway_error(result)) or "unexpected_api_response"
            raise APIRequestError(event["error"])
        serialized_result = json.dumps(result, ensure_ascii=False)
        if any(json.dumps(known_key, ensure_ascii=False)[1:-1] in serialized_result for known_key in known_keys):
            event["error"] = "unsafe_api_response"
            raise APIRequestError(event["error"])
        usage = result.get("usage")
        if usage is None and isinstance(result.get("output"), dict):
            usage = result["output"].get("usage")
        event["usage"] = usage
        return result

    def chat(self, content, *, model, uid, stage, json_format=False, max_tokens=4096, timeout=300):
        payload = {
            "model": model, "messages": [{"role": "user", "content": content}],
            "temperature": 0, "enable_thinking": False, "max_tokens": max_tokens,
        }
        if json_format:
            payload["response_format"] = {"type": "json_object"}
        result = self.post(self.chat_url, payload, uid=uid, stage=stage, timeout=timeout)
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
            "model": ocr_model(),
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
