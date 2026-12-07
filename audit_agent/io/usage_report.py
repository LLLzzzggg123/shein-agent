"""将 API 事件变成逐次调用明细和分类统计。

normalize_usage 统一对话与 OCR 回传的 token 字段，保留未知值及图片和缓存字段。
UsageMeter 按模型、阶段和任务汇总调用、用量、缓存覆盖、延迟和错误。
统计范围由 HTTP 调用事件决定，本地缓存和离线重放属于其他事件类型。
CLI 将报告写为 .usage.json 与 .usage.jsonl，保留同一批运行的汇总和明细。
"""

import datetime
import math
import os
import statistics
import tempfile
import time
from pathlib import Path

from ..contracts.official_protocol import write_json, write_rows


def _token(value):
    return value if type(value) is int and value >= 0 else None


def _nested(mapping, *keys):
    current = mapping
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def normalize_usage(usage):
    """把对话和 OCR 的 usage 归一为同一组字段。"""
    if not isinstance(usage, dict):
        usage = {}
    prompt = _token(usage.get("prompt_tokens"))
    if prompt is None:
        prompt = _token(usage.get("input_tokens"))
    completion = _token(usage.get("completion_tokens"))
    if completion is None:
        completion = _token(usage.get("output_tokens"))
    total = _token(usage.get("total_tokens"))
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    cached = _nested(usage, "prompt_tokens_details", "cached_tokens")
    if cached is None:
        cached = _nested(usage, "input_tokens_details", "cached_tokens")
    if cached is None:
        cached = usage.get("cached_tokens")
    cached = _token(cached)
    image = _nested(usage, "prompt_tokens_details", "image_tokens")
    if image is None:
        image = _nested(usage, "input_tokens_details", "image_tokens")
    if image is None:
        image = usage.get("image_tokens")
    image = _token(image)
    hit_rate = None
    if cached is not None and prompt is not None and prompt > 0:
        hit_rate = cached / prompt
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
        "cached_tokens": cached,
        "image_tokens": image,
        "cache_hit_rate": hit_rate,
    }


def _sum(records, key):
    values = [record[key] for record in records if record[key] is not None]
    return sum(values) if values else None


def _cache_summary(records):
    measured = [record for record in records
                if record["cached_tokens"] is not None
                and record["prompt_tokens"] is not None
                and record["prompt_tokens"] > 0]
    cached = sum(record["cached_tokens"] for record in measured)
    prompt = sum(record["prompt_tokens"] for record in measured)
    return {
        "cached_tokens": cached if measured else None,
        "prompt_tokens": prompt if measured else None,
        "hit_rate": cached / prompt if prompt else None,
        "calls_with_data": len(measured),
        "calls_total": len(records),
        "coverage": len(measured) / len(records) if records else None,
    }


def _latency_summary(records):
    values = sorted(record["latency_ms"] for record in records
                    if record["latency_ms"] is not None)
    if not values:
        return {"mean": None, "median": None, "p95": None, "max": None, "total": None}
    return {
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
        "p95": round(values[math.ceil(len(values) * 0.95) - 1], 3),
        "max": round(values[-1], 3),
        "total": round(sum(values), 3),
    }


def _tokens(records):
    return {
        "prompt": _sum(records, "prompt_tokens"),
        "completion": _sum(records, "completion_tokens"),
        "total": _sum(records, "total_tokens"),
        "cached": _sum(records, "cached_tokens"),
        "image": _sum(records, "image_tokens"),
    }


def _bucket(records):
    return {
        "calls": len(records),
        "errors": sum(1 for record in records if record["error"]),
        "tokens": _tokens(records),
        "api_cache": _cache_summary(records),
        "latency_ms": _latency_summary(records),
    }


def _group(records, key):
    grouped = {}
    for record in records:
        grouped.setdefault(str(record[key]), []).append(record)
    return {name: _bucket(group) for name, group in sorted(grouped.items())}


class UsageMeter:
    """在 HTTP 调用边界记录 token、缓存命中和延迟。"""

    def __init__(self):
        self.records = []
        self.started_at = datetime.datetime.now(datetime.timezone.utc)
        self._started = time.monotonic()

    def record(self, *, audit_unit_id, stage, model, endpoint, usage, latency_ms, error=None, key_slot=None):
        record = {
            "audit_unit_id": audit_unit_id,
            "stage": stage,
            "model": model,
            "endpoint": endpoint,
            **normalize_usage(usage),
            "latency_ms": round(float(latency_ms), 3),
            "error": error,
        }
        if key_slot is not None:
            record["key_slot"] = key_slot
        self.records.append(record)
        return record

    def record_events(self, events):
        """汇总已记录的接口调用，过滤本地分流、缓存和重放事件。"""
        for event in events:
            if event.get("kind") == "api_call" and not event.get("replayed"):
                self.record(audit_unit_id=event["audit_unit_id"], stage=event["stage"], model=event["model"],
                            endpoint=event["endpoint"], usage=event.get("usage"),
                            latency_ms=event["latency_ms"], error=event.get("error"),
                            key_slot=event.get("key_slot"))

    def summary(self, extra=None):
        finished_at = datetime.datetime.now(datetime.timezone.utc)
        result = {
            "started_at": self.started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_s": round(time.monotonic() - self._started, 3),
            "calls": len(self.records),
            "errors": sum(1 for record in self.records if record["error"]),
            "calls_without_usage": sum(
                all(record[key] is None for key in
                    ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "image_tokens"))
                for record in self.records
            ),
            "tokens": _tokens(self.records),
            "api_cache": _cache_summary(self.records),
            "by_stage": _group(self.records, "stage"),
            "by_model": _group(self.records, "model"),
            "by_task": _group(self.records, "audit_unit_id"),
            "latency_ms": _latency_summary(self.records),
            "error_calls": [
                {"audit_unit_id": record["audit_unit_id"], "stage": record["stage"],
                 "model": record["model"], "endpoint": record["endpoint"],
                 "error": record["error"], "latency_ms": record["latency_ms"],
                 **({"key_slot": record["key_slot"]} if "key_slot" in record else {})}
                for record in self.records if record["error"]
            ],
        }
        if extra:
            result.update(extra)
        return result

    def write(self, json_path, jsonl_path, extra=None):
        """写入汇总 JSON 和逐次调用 JSONL，返回本次汇总。"""
        json_path = Path(json_path)
        jsonl_path = Path(jsonl_path)
        if json_path.resolve() == jsonl_path.resolve():
            raise ValueError("用量汇总和明细需要分别指定输出路径")
        if any(path.exists() or path.is_symlink() for path in (json_path, jsonl_path)):
            raise FileExistsError("用量输出已存在，请选择新的路径")
        json_path.parent.mkdir(parents=True, exist_ok=True)
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        summary = self.summary(extra=extra)
        with tempfile.TemporaryDirectory(prefix=".audit-usage-", dir=json_path.parent) as temporary:
            staged = Path(temporary) / "summary.json"
            write_json(staged, summary)
            write_rows(jsonl_path, self.records)
            try:
                os.link(staged, json_path)
            except OSError:
                jsonl_path.unlink(missing_ok=True)
                raise
        return summary


def usage_paths(prefix):
    """为同一次运行生成配对的汇总与明细文件名。"""
    return Path(f"{prefix}.usage.json"), Path(f"{prefix}.usage.jsonl")
