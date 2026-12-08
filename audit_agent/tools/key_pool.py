"""Process-wide credential slots and request admission for the Qwen gateway."""

import os
import re
import shlex
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from threading import Condition, Lock
from time import monotonic


DEFAULT_CONCURRENCY = 4
DEFAULT_QUEUE_TIMEOUT = 65
QUEUE_MESSAGE = "排队中，等一个空闲名额"
QUEUE_TIMEOUT_MESSAGE = "等待空闲名额超时，请稍后重试。"
CONFIG_ERROR = "密钥池配置无法读取，请检查槽位写法和文件权限。"
SLOT_LINE = re.compile(r"\s*(#\s*)?(?:export\s+)?OPENAI_API_KEY_([1-9][0-9]*)\s*=(.*)")
LEGACY_LINE = re.compile(r"\s*(?:export\s+)?OPENAI_API_KEY\s*=(.*)")
DEFAULT_SLOTS = range(1, 7)


def mask_key(key):
    prefix = key[:3] if len(key) > 3 and re.fullmatch(r"[A-Za-z0-9_-]{3}", key[:3]) else ""
    return f"{prefix}…"


def _read_key(value):
    values = shlex.split(value, comments=True)
    key = values[0] if values else ""
    if len(values) > 1 or any(not 33 <= ord(char) <= 126 for char in key):
        raise ValueError(CONFIG_ERROR)
    return key


def read_slots(path):
    """Read literal slot assignments and placeholder comments without executing the file."""
    slots = dict.fromkeys(DEFAULT_SLOTS, "")
    for line in path.read_text(encoding="utf-8").splitlines():
        match = SLOT_LINE.fullmatch(line)
        if not match:
            continue
        comment, number, value = match.groups()
        number = int(number)
        if comment:
            slots.setdefault(number, "")
            continue
        slots[number] = _read_key(value)
    keys = [key for key in slots.values() if key]
    if len(keys) != len(set(keys)):
        raise ValueError(CONFIG_ERROR)
    return dict(sorted(slots.items()))


def _read_legacy_key(path):
    key = ""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if match := LEGACY_LINE.fullmatch(line):
                key = _read_key(match[1])
    except FileNotFoundError:
        pass
    return key


def keypool_file():
    return Path(os.environ.get("O2_KEYPOOL_FILE") or Path.home() / ".o2_keypool.env").expanduser()


def live_env_file():
    return Path(os.environ.get("O2_LIVE_ENV") or Path.home() / ".o2_live.env").expanduser()


def _read_configuration(path, live_path, *, use_pool, prefer_pool, legacy_key):
    if use_pool:
        try:
            return read_slots(path), "pool"
        except FileNotFoundError:
            if prefer_pool and not legacy_key:
                legacy_key = _read_legacy_key(live_path)
    return dict.fromkeys(DEFAULT_SLOTS, "") | {1: legacy_key}, "legacy" if legacy_key else "demo"


@dataclass
class _Credential:
    key: str = field(repr=False)
    in_flight: int = 0
    calls: int = 0
    rate_limits: int = 0
    http_429s: int = 0
    cooldown_until: float = 0
    backoff: int = 0
    last_selected: int = 0


@dataclass(frozen=True)
class _Lease:
    slot: int
    credential: _Credential = field(repr=False)
    rate_limits_at_start: int
    pooled: bool

    @property
    def key(self):
        return self.credential.key


@dataclass(frozen=True)
class SlotStatus:
    number: int
    mask: str | None
    in_flight: int = 0
    calls: int = 0
    http_429s: int = 0
    cooldown_seconds: float = 0


@dataclass(frozen=True)
class PoolStatus:
    mode: str
    slots: tuple[SlotStatus, ...]
    waiting: int
    concurrency: int
    queue_timeout: float
    config_error: str | None


class KeyPool:
    def __init__(self):
        self._condition = Condition()
        self._slots = dict.fromkeys(DEFAULT_SLOTS)
        self._credentials = {}
        self._selection = self._waiting = 0
        self._mode = "demo"
        self._concurrency = DEFAULT_CONCURRENCY
        self._queue_timeout = DEFAULT_QUEUE_TIMEOUT
        self._config_error = None

    def configure(self, slots, *, mode, concurrency, queue_timeout, config_error=None):
        with self._condition:
            for key in slots.values():
                if key and key not in self._credentials:
                    self._credentials[key] = _Credential(key)
            self._slots = {number: self._credentials.get(key) for number, key in slots.items()}
            self._mode = mode
            self._concurrency = concurrency
            self._queue_timeout = queue_timeout
            self._config_error = config_error
            self._prune()
            self._condition.notify_all()

    def flag_config_error(self):
        with self._condition:
            self._config_error = CONFIG_ERROR

    def _prune(self):
        active = {credential.key for credential in self._slots.values() if credential}
        self._credentials = {key: credential for key, credential in self._credentials.items()
                             if key in active or credential.in_flight}

    def available(self):
        with self._condition:
            return any(self._slots.values())

    def targets(self, slot=None):
        with self._condition:
            keys = {state.key for number, state in self._slots.items()
                    if state and (slot is None or slot == number)}
            return keys, self._queue_timeout

    def acquire(self, attempted, timeout, *, slot=None):
        """Reserve a slot, return None for removed targets, or raise on queue timeout."""
        deadline = monotonic() + timeout
        queued = False
        with self._condition:
            try:
                while True:
                    candidates = [(number, state) for number, state in self._slots.items()
                                  if state and state.key not in attempted and (slot is None or slot == number)]
                    if not candidates:
                        return None
                    now = monotonic()
                    if queued and now >= deadline:
                        raise TimeoutError(QUEUE_TIMEOUT_MESSAGE)
                    pooled = self._mode == "pool"
                    idle = [(number, state) for number, state in candidates if not pooled
                            or (state.in_flight < self._concurrency and state.cooldown_until <= now)]
                    if idle:
                        number, state = min(idle, key=lambda entry: (entry[1].in_flight, entry[1].last_selected))
                        self._selection += 1
                        state.last_selected = self._selection
                        state.in_flight += 1
                        state.calls += 1
                        return _Lease(number, state, state.rate_limits, pooled)
                    if not queued:
                        self._waiting += 1
                        queued = True
                    ready = min((state.cooldown_until for _, state in candidates if state.cooldown_until > now),
                                default=deadline)
                    self._condition.wait(max(0, min(ready, deadline, now + 60) - now))
            finally:
                if queued:
                    self._waiting -= 1

    def release(self, lease, *, rate_limited, http_429, succeeded, auth_failed=False):
        with self._condition:
            state = lease.credential
            state.in_flight -= 1
            if auth_failed and lease.pooled and self._slots.get(lease.slot) is state:
                # 401 表示密钥鉴权失败。重新读取配置前跳过该槽位。
                self._slots[lease.slot] = None
            if rate_limited:
                state.rate_limits += 1
                state.http_429s += http_429
                now = monotonic()
                if lease.pooled and state.cooldown_until <= now:
                    state.backoff = min(state.backoff * 2 or 2, 60)
                    state.cooldown_until = now + state.backoff
            elif succeeded and state.rate_limits == lease.rate_limits_at_start:
                state.backoff = 0
            if state.in_flight == 0 and not any(active is state for active in self._slots.values()):
                self._credentials.pop(state.key, None)
            self._condition.notify_all()

    def snapshot(self):
        with self._condition:
            now = monotonic()
            slots = tuple(
                SlotStatus(number, mask_key(state.key), state.in_flight, state.calls, state.http_429s,
                           max(0, state.cooldown_until - now)) if state else SlotStatus(number, None)
                for number, state in self._slots.items()
            )
            return PoolStatus(self._mode, slots, self._waiting, self._concurrency,
                              self._queue_timeout, self._config_error)


_config_lock = Lock()
_pool = KeyPool()
_source = None


def _positive(raw, default, convert):
    try:
        value = convert(raw)
        if value > 0 and isfinite(value):
            return value
    except (TypeError, ValueError, OverflowError):
        pass
    return default


def configured_pool(*, reload=False, prefer_pool=False):
    """Return the shared workbench/CLI pool and optionally reread the slot file."""
    global _source
    legacy = os.environ.get("OPENAI_API_KEY")
    key = (legacy or "").strip()
    # run_demo.sh sets an explicit empty key. Let conventional CLI callers
    # explicitly select a legacy key unless run_live.sh enables pool priority.
    prefer_pool = prefer_pool or os.environ.get("O2_KEYPOOL_ENABLED") == "1"
    use_pool = legacy is None or (bool(key) and prefer_pool)
    path, live_path = keypool_file(), live_env_file()
    concurrency = _positive(os.environ.get("O2_KEY_CONCURRENCY"), DEFAULT_CONCURRENCY, int)
    timeout = _positive(os.environ.get("O2_KEY_QUEUE_TIMEOUT"), DEFAULT_QUEUE_TIMEOUT, float)
    source = (path, live_path, use_pool, prefer_pool, key, concurrency, timeout)
    with _config_lock:
        if source == _source and not reload:
            return _pool
        error = None
        try:
            slots, mode = _read_configuration(path, live_path, use_pool=use_pool, prefer_pool=prefer_pool, legacy_key=key)
        except (OSError, ValueError):
            if source == _source:
                _pool.flag_config_error()
                return _pool
            slots, mode, error = dict.fromkeys(DEFAULT_SLOTS, ""), "pool", CONFIG_ERROR
        _pool.configure(slots, mode=mode, concurrency=concurrency, queue_timeout=timeout, config_error=error)
        _source = source
        return _pool
