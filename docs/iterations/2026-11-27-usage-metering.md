# 迭代 002：API 用量与上下文缓存计量

## 摘要

本轮新增独立的 API 计量层，用来回答三个问题：

1. 每个审核任务实际调用了多少次 API
2. 每次调用和每个任务消耗了多少 token
3. API 上下文缓存命中了多少 token，命中率是多少

该功能只做观测：不计算费用，不修改 `predictions.jsonl`，也不改变 `cost_units`。

> 本文是迭代记录。最短使用步骤见第 3 节，完整字段、缓存口径和常见问题见 [API 用量与缓存报告说明](../usage-reporting.md)。

## 版本与范围

| 项 | 值 |
| --- | --- |
| 日期 | 2026-11-27 |
| 分支 | `feat/usage-metering` |
| 基于 | `main`（`6d6c0eb`） |
| 代码提交 | `84c06fc` |
| 迭代标签 | `iteration-02` |
| 审核模型 | `qwen3.7-flash` |
| OCR 模型 | `qwen3.5-ocr` |
| 数据 | 公开开发集，验证只做对账与 1 条冒烟 |
| 官方输出 | 不变 |

## 1. 解决的问题

之前每次 API 调用的 `usage` 只散落在 `.memory.jsonl` 的事件里，缺少统一汇总：

- 无法直接看出一个任务的总 token
- 无法按 stage、模型或运行汇总
- 没有 API 上下文缓存命中率
- 失败调用没有单独的计量记录
- `build --compile-plans` 的调用与 `infer` 的调用没有统一口径

本轮把计量放到 `QwenClient.post`，所有对话、OCR 和规则分析调用都会经过这里。

## 2. 改动

### 2.1 新增 `audit_agent/usage.py`

- `normalize_usage`：把对话和 OCR 的 usage 归一成同一组字段
  - 对话：`prompt_tokens` / `completion_tokens` / `prompt_tokens_details.cached_tokens`
  - OCR：`input_tokens` / `output_tokens` / `input_tokens_details.image_tokens`
- `UsageMeter`：按调用记录、按任务/stage/model 聚合、计算缓存命中率和延迟统计
- `UsageMeter.write`：写出汇总 JSON 和逐次调用 JSONL

### 2.2 `audit_agent/client.py`

- `post` 统一计时
- 成功调用记录 `usage`
- 失败调用记录错误和延迟，token 保持未知
- `post` 之外没有新的 HTTP 出口，因此不会漏调用

### 2.3 `audit_agent/cli.py`

`infer` 生成：

```text
predictions.jsonl.usage.jsonl   每次调用一行
predictions.jsonl.usage.json    运行汇总
```

`build --compile-plans` 生成：

```text
<build>.build.usage.jsonl
<build>.build.usage.json
```

`infer` 结束时在 stdout 打印一行摘要。

### 2.4 测试

新增 `tests/test_usage.py`，14 个离线测试覆盖：

- 对话 usage、OCR usage、缺失 usage
- `total_tokens` 推导、缓存命中率
- 按 stage/task 聚合、错误调用、延迟统计
- 报告写入
- `QwenClient.chat` / `read_image` / HTTP 错误是否经过 meter

## 3. 如何使用

前提：已经构建好产物，`.env` 中已填写 `OPENAI_API_KEY`。

### 3.1 审核并生成报告

```bash
PY=/data/hjt1/anaconda4/envs/Agent/bin/python3
export O2_PACK="$PWD/O2_AI商品审核官_资料包"

$PY -m audit_agent infer \
  --input "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts result/build-flash \
  --out result/predictions.jsonl
```

运行后会在 `result/` 下生成：

```text
predictions.jsonl                 官方审核输出
predictions.jsonl.trace.jsonl     模型原始响应
predictions.jsonl.memory.jsonl    分流/回退/规则缓存事件
predictions.jsonl.usage.jsonl     每次 API 调用一行
predictions.jsonl.usage.json      本次运行汇总
```

`infer` 结束时 stdout 会打印一行摘要：

```json
{"calls":2,"tokens":5622,"cached_tokens":0,"api_cache_hit_rate":0.0,"cache_coverage":0.5,"errors":0,"usage_report":"result/predictions.jsonl.usage.json"}
```

### 3.2 查看任务级和逐次调用数据

```bash
# 运行汇总：总 token、按 stage/model/task 聚合、缓存命中率
cat result/predictions.jsonl.usage.json

# 逐次调用：每次请求的 token、缓存、延迟和错误
head result/predictions.jsonl.usage.jsonl
```

### 3.3 build 阶段也记录

只有加 `--compile-plans` 时 `build` 才会调用模型：

```bash
$PY -m audit_agent build \
  --rules "$O2_PACK/04_最小对接样例/rules.jsonl" \
  --config "$O2_PACK/04_最小对接样例/config.json" \
  --out result/build-usage \
  --compile-plans
```

会额外生成：

```text
result/build-usage.build.usage.jsonl
result/build-usage.build.usage.json
```

普通 `build` 是离线的，不调用 API，也不会生成用量报告。

完整的字段解释、缓存计算方式和常见问题见 [API 用量与缓存报告说明](../usage-reporting.md)。

## 4. 报告字段

每次调用：

```json
{
  "audit_unit_id": "u...",
  "stage": "ocr_audit",
  "model": "qwen3.7-flash",
  "endpoint": "chat",
  "prompt_tokens": 3522,
  "completion_tokens": 245,
  "total_tokens": 3767,
  "cached_tokens": 0,
  "image_tokens": null,
  "cache_hit_rate": 0.0,
  "latency_ms": 2809.18,
  "error": null
}
```

运行汇总包含：

- `tokens.prompt` / `completion` / `total` / `cached` / `image`
- `api_cache`：命中 token、参与计算的 prompt token、命中率、覆盖的调用数
- `by_stage` / `by_model` / `by_task`
- `latency_ms`：均值、中位数、P95、最大值、总和
- `error_calls` 和 `calls_without_usage`

## 5. 缓存口径

只统计 API 上下文缓存：

```text
单次命中率 = cached_tokens / prompt_tokens
整体命中率 = sum(cached_tokens) / sum(prompt_tokens)
```

分母只包含响应里实际带缓存字段、且 `prompt_tokens > 0` 的调用，同时报告：

```text
calls_with_data / calls_total / coverage
```

OCR 响应没有缓存字段时：

- `cached_tokens` 记为 `null`
- `cache_hit_rate` 记为 `null`
- 不进入缓存命中率分母

本地规则解读缓存不属于本轮统计范围。

## 6. 验证

### 6.1 与现有事件对账

用 `result/baseline-2b/predictions.jsonl.memory.jsonl` 的 83 次真实调用回放计量层：

| 指标 | 事件直接汇总 | UsageMeter |
| --- | ---: | ---: |
| 调用数 | 83 | 83 |
| prompt token | 394,810 | 394,810 |
| completion token | 18,763 | 18,763 |
| total token | 413,573 | 413,573 |
| cached token | 6,912 | 6,912 |
| image token | 154,732 | 154,732 |
| 缓存命中率 | 1.84% | 1.84% |
| 缓存覆盖率 | 71/83 | 71/83 |

按 stage：`image_audit` 59 次、`ocr` 12 次、`ocr_audit` 12 次。所有数值一致。

### 6.2 单条 OCR 路由冒烟

任务：`u68bac...`（R050@3.0，1 份材料），使用已有规则缓存。

```text
调用：2 次（ocr + ocr_audit）
总 token：5,622
prompt：5,155
completion：467
cached：0
缓存覆盖率：0.5
```

逐次记录：

| stage | model | prompt | completion | total | cached | cache rate |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `ocr` | `qwen3.5-ocr` | 1,633 | 222 | 1,855 | null | null |
| `ocr_audit` | `qwen3.7-flash` | 3,522 | 245 | 3,767 | 0 | 0% |

验证结果：

- 两条调用记录之和等于汇总的 5,622 token
- OCR 没有缓存字段，正确记为 `null`
- `ocr_audit` 的缓存字段为 0，正确记入分母
- `predictions.jsonl` 通过官方 `prediction_errors` 校验
- 输出字段没有新增，`cost_units` 仍为 `null`

## 7. 变化与影响

- 新增 sidecar 文件，不改变官方预测文件
- 每次 API 调用多了 `latency_ms` 和统一 token 字段
- 失败调用也进入报告，token 未知保持未知
- `build --compile-plans` 和 `infer` 使用同一套计量
- 不做货币费用，不填 `cost_units`
- 不统计本地规则缓存；后续如有需要可以单独加

## 8. 结论与下一步

本轮没有提升开发集准确率，属于基础观测能力：

- 现在可以直接看到运行级、任务级、stage 级和单次调用级 token
- 可以量化 API 上下文缓存命中率和数据覆盖率
- 所有调用都经过同一个边界，后续加预算、告警或费用表都不需要再改调用点

下一步可以基于这份报告：

1. 观察规则解读、OCR、原图审核各阶段的 token 占比
2. 评估双 Agent 质询层带来的额外调用和 token
3. 如需费用，再在报告上增加价格表，不必改 HTTP 层

分支 `feat/usage-metering` 保持独立，未合并到 `main`。报告字段和读法见[API 用量与缓存报告说明](../usage-reporting.md)。
