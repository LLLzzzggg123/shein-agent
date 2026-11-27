# O2 商品审核 Agent

从仓库根目录运行 `python3 -m audit_agent`。Agent 使用 Python 3.10+ 标准库，在 Linux 上用文件锁共享规则缓存。官方资料整包放在仓库根目录的 `O2_AI商品审核官_资料包/`，默认加载其中的 `02_协议与评分/校验工具`；也可以用 `O2_PACK` 指向其他资料包目录，或用 `O2_PROTOCOL_DIR` 单独指定校验工具。

| 文件 | 职责 |
| --- | --- |
| `cli.py` | 处理 `build`、`infer` 参数、读写批量任务与日志 |
| `artifacts.py` | 把规则、模型、提示词及可选规则解读打包为版本化产物，读入时复核 SHA-256 |
| `pipeline.py` | 运行单条审核，包括原图、OCR、回退和格式重试 |
| `client.py` | 调用千问审核和 OCR 接口，记录 token、缓存和延迟 |
| `usage.py` | 归一化 usage，生成逐次调用和运行汇总报告 |
| `prompts.py`、`rules.py` | 存放提示词以及规则解读的校验和缓存 |
| `protocol.py` | 将模型 JSON 的材料序号映射回真实材料 ID 和源页码，调用官方协议校验工具 |

## 构建与审核

默认 `build` 离线构建规则产物。构建时可用 `--model` 覆盖配置，配置中没有模型时使用 `qwen3.7-flash`。

```bash
export O2_PACK="$PWD/O2_AI商品审核官_资料包"

python3 -m audit_agent build \
  --rules "$O2_PACK/04_最小对接样例/rules.jsonl" \
  --config "$O2_PACK/04_最小对接样例/config.json" \
  --out result/build-flash
```

在 `.env` 或运行环境设置 `OPENAI_API_KEY` 后执行审核。`.env` 位于仓库根目录，已被 `.gitignore` 排除，启动时自动读取；已存在的环境变量优先。`OPENAI_BASE_URL` 和 `QWEN_OCR_BASE_URL` 可覆盖默认千问网关。审核结果旁会生成 `.trace.jsonl`、`.memory.jsonl`、`.usage.jsonl` 和 `.usage.json`，分别记录模型响应、分流/回退事件、逐次调用用量和运行汇总。每次运行使用新的输出路径。

```bash
python3 -m audit_agent infer \
  --input "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts result/build-flash \
  --out result/predictions.jsonl
```

默认 `--routing conservative` 只在规则选 `ocr` 时尝试文字审核。`--routing image` 对所有任务用原图，`--routing hybrid` 也会在 `conditional` 时尝试 OCR。没有预编译规则解读时，首次遇到规则才调用模型，缓存默认写在输出旁的 `.rule-memory/`，也可以用 `--memory-dir` 指定。

在 `build` 时加 `--compile-plans`，会调用模型解读输入中的所有规则版本，并把可用结果与提示词一起纳入哈希清单。解读失败的版本固定走原图，其失败原因随构建产物保留。用该产物 `infer` 时会直接读取冻结的解读结果。`build` 的用量会写到 `.build.jsonl`、`.build.usage.jsonl` 和 `.build.usage.json`。

本入口覆盖 `build` 和 `infer`，图片支持 PNG 和 JPEG。官方的标注、反馈迭代和评估插件示例可以在原资料目录单独运行。实验汇总见[项目 README](../README.md)，用量与缓存报告的使用说明见[报告说明](../docs/usage-reporting.md)，设计与验证见[迭代 002](../docs/iterations/2026-11-27-usage-metering.md)。
