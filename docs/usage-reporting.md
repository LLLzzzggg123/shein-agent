# API 用量与缓存报告说明

本文说明 `audit_agent` 新增的 API 计量功能：每次调用消耗了多少 token、API 上下文缓存命中了多少、报告文件在哪里、字段怎么读。

## 1. 功能范围

所有对话、OCR 和规则分析请求都经过 `QwenClient.post`，由 `io/usage_report.py` 汇总：

- 每次 API 调用的 token 和延迟
- 每个任务、每个 stage、每个模型的 token 汇总
- API 上下文缓存命中率和覆盖率
- 失败调用和缺失 usage 的调用

本功能只做观测：

- 不计算货币费用
- 不修改 `predictions.jsonl`
- 不填 `cost_units`，官方输出保持原样
- 不统计本地规则解读缓存，只统计 API 上下文缓存

## 2. 快速开始

```bash
PY=python3
export O2_PACK="$PWD/O2_AI商品审核官_资料包"

# 构建产物
$PY -m audit_agent build \
  --rules "$O2_PACK/04_最小对接样例/rules.jsonl" \
  --config "$O2_PACK/04_最小对接样例/config.json" \
  --out result/build-usage

# 审核
$PY -m audit_agent infer \
  --input "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts result/build-usage \
  --out result/predictions.jsonl
```

`infer` 结束时会打印一行摘要：

```json
{"calls":2,"tokens":5622,"cached_tokens":0,"api_cache_hit_rate":0.0,"cache_coverage":0.5,"errors":0,"usage_report":"result/predictions.jsonl.usage.json"}
```

## 3. 报告文件

### 3.1 `infer`

```text
result/predictions.jsonl
result/predictions.jsonl.trace.jsonl
result/predictions.jsonl.memory.jsonl
result/predictions.jsonl.usage.jsonl   每次调用一行
result/predictions.jsonl.usage.json    本次运行汇总
```

### 3.2 `build --compile-plans`

```text
result/build-usage.build.usage.jsonl
result/build-usage.build.usage.json
```

不带 `--compile-plans` 时，`build` 是离线的，不会产生 API 用量报告。

## 4. 逐次调用字段

`*.usage.jsonl` 每行对应一次真实 HTTP 调用：

| 字段 | 说明 |
| --- | --- |
| `audit_unit_id` | 任务 ID；`infer` 的规则分析使用触发它的任务 ID，`build` 的规则分析使用规则版本 |
| `stage` | `rule_analysis`、`image_audit`、`ocr`、`ocr_audit`、`b001_evidence`、`advanced_evidence` |
| `model` | 实际模型 |
| `endpoint` | 接口地址，省略用户信息和查询参数 |
| `prompt_tokens` | 对话的 prompt token；OCR 的 input token |
| `completion_tokens` | 对话的 completion token；OCR 的 output token |
| `total_tokens` | API 返回的本次总量；缺失时由 prompt + completion 推导 |
| `cached_tokens` | API 上下文缓存命中的 token；没有字段时为 `null` |
| `image_tokens` | 图片 token，属于 prompt/input 的一部分，不额外加到总量 |
| `cache_hit_rate` | `cached_tokens / prompt_tokens`；无法计算时为 `null` |
| `latency_ms` | 本次 HTTP 调用耗时 |
| `error` | HTTP 错误或解析错误；成功为 `null` |

示例：

```json
{"audit_unit_id":"u68bac...","stage":"ocr","model":"qwen3.5-ocr","endpoint":"https://maas.qianwenaiapi.com/api/v1/services/aigc/multimodal-generation/generation","prompt_tokens":1633,"completion_tokens":222,"total_tokens":1855,"cached_tokens":null,"image_tokens":1532,"cache_hit_rate":null,"latency_ms":4042.051,"error":null}
```

注意：

- `cached_tokens` 是 `prompt_tokens` 的子集，**不要重复加到 total**
- `image_tokens` 也是 prompt/input 的细分，**不是额外的 token**
- `cached_tokens: 0` 表示 API 明确报告了缓存字段但未命中
- `cached_tokens: null` 表示 API 没有提供缓存字段，不能当作 0

## 5. 运行汇总字段

`*.usage.json` 是一个对象，主要字段：

| 字段 | 说明 |
| --- | --- |
| `started_at` / `finished_at` / `duration_s` | 计量层起止时间和运行时长 |
| `calls` | 总调用次数，包含失败调用 |
| `errors` | 失败调用次数 |
| `calls_without_usage` | 没有拿到 token 的调用数 |
| `tokens` | `prompt` / `completion` / `total` / `cached` / `image` 总和 |
| `api_cache` | 缓存命中 token、参与计算的 prompt token、命中率、覆盖调用数 |
| `by_stage` | 按 stage 聚合的 calls/tokens/cache/latency |
| `by_model` | 按模型聚合 |
| `by_task` | 按任务聚合；`infer` 按 `audit_unit_id`，`build` 按规则版本 |
| `latency_ms` | 平均、中位数、P95、最大值、总和 |
| `error_calls` | 失败调用明细 |
| `artifact_version` / `tasks` / `routing` / `mode` | 本次运行上下文 |

示例（节选）：

```json
{
  "calls": 2,
  "tokens": {"prompt": 5155, "completion": 467, "total": 5622, "cached": 0, "image": 1532},
  "api_cache": {
    "cached_tokens": 0,
    "prompt_tokens": 3522,
    "hit_rate": 0.0,
    "calls_with_data": 1,
    "calls_total": 2,
    "coverage": 0.5
  },
  "by_stage": {
    "ocr": {"calls": 1, "tokens": {"total": 1855}},
    "ocr_audit": {"calls": 1, "tokens": {"total": 3767}}
  }
}
```

`by_task` 适合回答“这个任务总共用了多少 token”；`by_stage` 适合看规则分析、OCR、审核各占多少；`by_model` 适合看两个模型的用量分布。

## 6. API 上下文缓存怎么算

### 6.1 单次

```text
cache_hit_rate = cached_tokens / prompt_tokens
```

只有同时满足以下条件才计算：

- API 响应里有 `cached_tokens`
- `prompt_tokens > 0`

否则记为 `null`。

### 6.2 运行级

```text
hit_rate = sum(cached_tokens) / sum(prompt_tokens)
```

分母只包含 **实际提供缓存字段** 的调用，并同时报告：

```text
calls_with_data / calls_total / coverage
```

这样不会把“没有缓存字段”的 OCR 调用当成“未命中”混进分母。

### 6.3 已知数据示例

用 `result/baseline-2b/predictions.jsonl.memory.jsonl` 的 83 次真实调用对账：

```text
calls: 83
tokens.prompt: 394,810
tokens.completion: 18,763
tokens.total: 413,573
tokens.cached: 6,912
tokens.image: 154,732
api_cache.hit_rate: 1.84%
api_cache.coverage: 71/83 = 85.5%
```

按 stage：`image_audit` 59 次、`ocr` 12 次、`ocr_audit` 12 次。计量层汇总与事件直接汇总完全一致。

## 7. 单条冒烟示例

任务 `u68bac...`（R050@3.0，OCR 路由）：

```text
calls: 2
tokens.total: 5,622
tokens.prompt: 5,155
tokens.completion: 467
tokens.cached: 0
api_cache.hit_rate: 0%
api_cache.coverage: 0.5
```

| stage | model | prompt | completion | total | cached | cache rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `ocr` | `qwen3.5-ocr` | 1,633 | 222 | 1,855 | null | null |
| `ocr_audit` | `qwen3.7-flash` | 3,522 | 245 | 3,767 | 0 | 0% |

`cache_coverage` 是 0.5，因为 OCR 响应没有缓存字段，只有 `ocr_audit` 这一次对话调用进入了缓存分母。

## 8. 常见问题

### 为什么 `calls` 比任务数多？

一个任务可能包含：

- 规则解读调用
- 每份材料的 OCR 调用
- OCR 文字审核
- OCR 不足时的原图审核
- 格式校验失败后的重试

每次真实 HTTP 请求都会单独计数。

### 为什么 OCR 的 `cached_tokens` 是 `null`？

OCR 接口的 usage 里没有 `cached_tokens` 字段。`null` 表示“未知/未提供”，不是 0，也不进入运行级缓存分母。

### 为什么缓存命中率是 0% 而不是 `null`？

如果响应明确返回 `cached_tokens: 0`，说明这次调用有缓存字段但没命中，命中率就是 0%。如果连字段都没有，才是 `null`。

### 为什么 `cost_units` 还是 `null`？

按当前需求，本轮不做货币费用。用量报告独立生成，官方预测文件保持协议原样。

### 为什么没有看到 build 的用量报告？

只有 `build --compile-plans` 会调用模型并生成 `.build.usage.*`；普通 `build` 是离线的。

## 9. 限制

- 只统计 API 上下文缓存，不统计本地 `.rule-memory` 缓存
- 不计算货币费用
- 失败调用的 token 记为未知，不按 0 补齐
- 缓存命中率完全依赖 API 返回的字段；网关不返回时只能显示 `null`
- 图片 token 和缓存 token 都是 prompt/input 的细分，不能重复相加

## 10. 代码与版本

| 项 | 值 |
| --- | --- |
| 首次实现的分支 | `feat/usage-metering` |
| 基于 | `main`（`6d6c0eb`） |
| 代码提交 | `84c06fc` |
| 迭代标签 | `iteration-02` |
| 主要文件 | `audit_agent/io/usage_report.py`、`audit_agent/tools/qwen_client.py`、`audit_agent/workflows/infer.py`、`audit_agent/workflows/build.py` |
| 测试 | `tests/test_usage.py`，14 个离线测试 |

运行测试：

```bash
PY=python3
$PY -m unittest discover -s tests -v
```

本轮验证只做了“与 baseline-2b 事件对账”和“1 条 OCR 路由冒烟”，没有跑完整 64 条开发集。完整迭代记录见[2026-11-27 用量计量迭代](iterations/2026-11-27-usage-metering.md)。
