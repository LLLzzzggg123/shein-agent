"""Check the configured audit model without submitting an audit job."""

from dataclasses import dataclass
from shlex import quote

from audit_agent.config import audit_model
from audit_agent.tools.key_pool import QUEUE_TIMEOUT_MESSAGE, configured_pool, keypool_file, live_env_file
from audit_agent.tools.qwen_client import APIRequestError, POOL_ERROR_MESSAGES, QwenClient


MESSAGES = {
    "ok": "连接成功，模型已回应。",
    "missing_key": "未检测到密钥，工作台正在使用演示模式。",
    "invalid_key": "密钥不对或已过期。",
    "forbidden": "网关拒绝了请求，请检查密钥和模型访问权限。",
    "model_unavailable": "网关找不到请求的地址或模型，请核对审核端点和模型名。",
    "rate_limited": "请求太多或额度不足，请检查模型额度，稍后再试。",
    "unreachable": "暂时连不上审核端点，请检查服务器网络和网关地址。",
    "request_failed": "审核端点有回应，但模型未能完成自检请求。",
    "queue_timeout": QUEUE_TIMEOUT_MESSAGE,
}


def key_setup_command():
    """Generate the shell command for setting up a single key."""
    path = quote(str(live_env_file().absolute()))
    return f"""(
  set +x +v
  umask 077
  read -rsp '粘贴你的千问密钥，输入不会显示：' o2_key && printf '\\n' &&
    touch {path} && chmod 600 {path} &&
    printf 'OPENAI_API_KEY=%q\\n' "$o2_key" > {path}
)"""


def add_slot_command(slot):
    path = quote(str(keypool_file().absolute()))
    return f"""(
  set +x +v
  umask 077
  # 写入格式 OPENAI_API_KEY_{slot}=<你的千问密钥>
  read -rsp '粘贴你的千问密钥，输入不会显示：' o2_key && printf '\\n' &&
    [[ -n "$o2_key" ]] && touch {path} && chmod 600 {path} &&
    printf '\\nOPENAI_API_KEY_{slot}=%q\\n' "$o2_key" >> {path}
)"""


@dataclass(frozen=True)
class ConnectionCheck:
    status: str
    model: str
    key_mask: str
    reachable: bool | None = None
    latency_ms: float | None = None

    @property
    def message(self):
        return POOL_ERROR_MESSAGES.get(self.status) or MESSAGES[self.status]


def check_connection(*, pool=None, slot=None):
    pool = configured_pool() if pool is None else pool
    model = audit_model()
    if not pool.available():
        return ConnectionCheck("missing_key", model, "未设置")
    events = []
    client = QwenClient("", events, key_pool=pool, key_slot=slot)
    try:
        client.chat("请回复 OK。", model=model, uid="self-check", stage="self_check", max_tokens=8, timeout=10)
    except (APIRequestError, ValueError) as error:
        event = events[-1]
        status = {
            "missing_api_key": "missing_key",
            "http_401": "invalid_key",
            "http_403": "forbidden",
            "http_404": "model_unavailable",
            "http_429": "rate_limited",
            "rate_limited": "rate_limited",
            "key_queue_timeout": "queue_timeout",
            "api_keys_invalid": "api_keys_invalid",
            "api_pool_rate_limited": "api_pool_rate_limited",
        }.get(getattr(error, "code", None), "request_failed" if event.get("endpoint_reached") else "unreachable")
    else:
        status = "ok"
    event = events[-1]
    reached = None if status in ("missing_key", "queue_timeout") else event.get("endpoint_reached", False)
    return ConnectionCheck(status, model, event.get("key_slot", {}).get("mask", "—"), reached,
                           event.get("latency_ms"))
