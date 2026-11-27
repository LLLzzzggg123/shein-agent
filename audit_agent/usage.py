"""API 调用的 token 和上下文缓存统计。"""

import datetime
import statistics
import time
from pathlib import Path

from .protocol import write_json, write_rows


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
        "p95": round(values[min(len(values) - 1, int(len(values) * 0.95))], 3),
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

    def record(self, *, audit_unit_id, stage, model, endpoint, usage, latency_ms, error=None):
        record = {
            "audit_unit_id": audit_unit_id,
            "stage": stage,
            "model": model,
            "endpoint": endpoint,
            **normalize_usage(usage),
            "latency_ms": round(float(latency_ms), 3),
            "error": error,
        }
        self.records.append(record)
        return record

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
                 "error": record["error"], "latency_ms": record["latency_ms"]}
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
        json_path.parent.mkdir(parents=True, exist_ok=True)
        jsonl_path.parent.mkdir(parents=True, exist_ok=True)
        summary = self.summary(extra=extra)
        write_json(json_path, summary)
        write_rows(jsonl_path, self.records)
        return summary
