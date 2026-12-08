# O2 商品审核 Agent

从仓库根目录运行 `python3 -m audit_agent`。Agent 使用 Python 3.10+ 标准库，在 Linux 上用文件锁共享规则缓存。官方资料可整包放在仓库根目录的 `O2_AI商品审核官_资料包/`，也可直接位于仓库根目录；默认优先查找嵌套目录，`O2_PACK` 可指向其他资料包位置，`O2_PROTOCOL_DIR` 可单独指定校验工具。

| 文件 | 职责 |
| --- | --- |
| [`cli.py`](cli.py) | `build`、`infer`、`evaluate` 命令入口，装配默认依赖 |
| [`workflows/`](workflows/) | 构建、审核和评估的批量编排，以及单任务分流与规则解读缓存 |
| [`agents/`](agents/) | 直接审核、证据提取、规则解读和相关模型提示词 |
| [`business_rules/`](business_rules/) | 包装与证明文件核验、进阶规则函数、证据格式和公共比较方法 |
| [`tools/`](tools/) | 工具注册、图片加载和默认千问客户端 |
| [`core/`](core/) | 运行上下文、轨迹状态和名称注册 |
| [`contracts/`](contracts/) · [`io/`](io/) | 官方协议适配、规则产物和 API 用量报告 |
| [`plugins/`](plugins/) · [`evaluation/`](evaluation/) | 质量和证据插件、子进程执行与集中报告 |

## 命令与 API 调用链

`[API]` 标记对外模型请求，未标记的步骤在本地执行。

```text
python3 -m audit_agent → __main__.py → cli.py
├─ build → workflows/build.py → io/rule_artifacts.py
│  ├─ 默认 0 次 API
│  ├─ 加 --compile-plans → RuleInterpreter → [API] rule_analysis（按规则版本）
│  └─ 生成 engine/policy.json、artifact_manifest.json 和 B001 版本化 SOP
├─ infer → workflows/infer.py
│  ├─ io/rule_artifacts.py → business_rules/audit_policy.py → 校验并加载策略
│  ├─ workflows/audit_pipeline.py → 按规则编号@版本逐条分发
│  │  ├─ workflows/structured_audit.py
│  │  │  ├─ 需要看图 → EvidenceAgent → [API] b001_evidence 或 advanced_evidence
│  │  │  │  └─ 启用视觉变体时 → [API] advanced_visual_relation
│  │  │  └─ 校验证据 → 规则函数本地判定
│  │  └─ workflows/direct_audit.py
│  │     ├─ 普通构建，需分流且缓存未命中 → RuleInterpreter → [API] rule_analysis
│  │     ├─ 原图 → AuditAgent.ask_image() → [API] image_audit
│  │     └─ OCR → [API] ocr（每张图一次）
│  │        ├─ 文字非空 → AuditAgent.ask_ocr() → [API] ocr_audit
│  │        └─ 失败或证据不足 → 回退到原图 → [API] image_audit
│  └─ contracts/official_protocol.py、io/usage_report.py → 预测、轨迹、事件与 API 用量
└─ evaluate → workflows/evaluate.py → 本地 quality / evidence 插件
```

## 逐文件索引

每个 Python 文件顶部都有职责说明。按要改的内容选择入口。

### 命令和审核流程

| 文件 | 去这里做什么 |
| --- | --- |
| [`__init__.py`](__init__.py) | 查看供脚本直接导入的 Python 接口 |
| [`__main__.py`](__main__.py) | 查看 `python -m audit_agent` 如何启动 CLI |
| [`cli.py`](cli.py) | 改命令参数、切换默认工具、调整批次日志输出 |
| [`workflows/build.py`](workflows/build.py) · [`workflows/infer.py`](workflows/infer.py) | 复用或扩展批量构建和审核，继续使用当前命令协议 |
| [`workflows/evaluate.py`](workflows/evaluate.py) | 改独立评估输入、报告或插件执行入口 |
| [`workflows/audit_pipeline.py`](workflows/audit_pipeline.py) | 改规则版本如何选择审核路线，查结果校验和执行错误 |
| [`workflows/structured_audit.py`](workflows/structured_audit.py) | 改原图取证、格式重试、事实如何交给规则和轨迹怎么记录 |
| [`workflows/direct_audit.py`](workflows/direct_audit.py) | 改原图、OCR、原图回退的触发条件 |
| [`tools/image_loader.py`](tools/image_loader.py) | 改材料读取、图片传给模型的格式和会话页码 |
| [`agents/prompts.py`](agents/prompts.py) | 改 B001、直接审核、规则解读和 OCR 转录提示 |
| [`workflows/rule_plan_cache.py`](workflows/rule_plan_cache.py) · [`business_rules/rule_plan.py`](business_rules/rule_plan.py) | 改按版本缓存的条件和规则计划校验 |
| [`agents/audit_agent.py`](agents/audit_agent.py) · [`agents/evidence_agent.py`](agents/evidence_agent.py) | 调整直接审核与证据提取的模型任务 |
| [`agents/rule_interpreter.py`](agents/rule_interpreter.py) | 调整规则解读的模型调用、解析和重试 |

### 业务规则与证据

| 文件 | 去这里做什么 |
| --- | --- |
| [`business_rules/packaging_certificate.py`](business_rules/packaging_certificate.py) | 改 B001 的版本配置、包装阈值、材料冲突和证明核验 |
| [`business_rules/advanced/`](business_rules/advanced/) | 按 F01 至 F10 修改进阶规则、取证字段及判定逻辑 |
| [`business_rules/audit_policy.py`](business_rules/audit_policy.py) | 校验冻结策略，生成每个规则版本唯一的运行时路线 |
| [`business_rules/evidence_schema.py`](business_rules/evidence_schema.py) | 改事实状态、材料与页码引用或模型证据格式校验 |
| [`business_rules/checks.py`](business_rules/checks.py) | 查看条款检查结果、证据转换和 B001 的优先级 |
| [`business_rules/comparisons.py`](business_rules/comparisons.py) | 改公用的文本、型号和公历日期处理 |
| [`business_rules/capabilities.py`](business_rules/capabilities.py) | 复用存在性、相对数值边界与共同分组判断 |
| [`business_rules/decision.py`](business_rules/decision.py) · [`business_rules/rule_spec.py`](business_rules/rule_spec.py) | 查看内部结论、引用与冻结规则描述 |

### 工具、协议与报告

| 文件 | 去这里做什么 |
| --- | --- |
| [`tools/registry.py`](tools/registry.py) | 注册新工具或为测试替换指定实现 |
| [`tools/base.py`](tools/base.py) | 查看工具运行接口、返回类型和旧可调用函数的适配 |
| [`tools/qwen_client.py`](tools/qwen_client.py) | 改千问请求参数、OCR 响应解析和原始接口事件 |
| [`io/rule_artifacts.py`](io/rule_artifacts.py) | 改规则构建产物、版本哈希和读取校验 |
| [`contracts/official_protocol.py`](contracts/official_protocol.py) | 改官方协议适配、来源回填和 JSONL 文件输出 |
| [`io/usage_report.py`](io/usage_report.py) | 改 token、缓存、延迟、错误汇总或用量文件格式 |
| [`core/context.py`](core/context.py) · [`core/registry.py`](core/registry.py) | 查看批次与任务 ID、事件和轨迹，以及跨层注册方式 |
| [`plugins/base.py`](plugins/base.py) · [`plugins/registry.py`](plugins/registry.py) | 定义、登记和启停评估插件 |
| [`evaluation/runner.py`](evaluation/runner.py) · [`evaluation/worker.py`](evaluation/worker.py) · [`evaluation/metrics.py`](evaluation/metrics.py) | 子进程隔离、报告校验和质量指标调用 |
| [`plugins/quality.py`](plugins/quality.py) · [`plugins/evidence.py`](plugins/evidence.py) | 修改本地结论或证据指标 |

各子目录的 `__init__.py` 说明包的职责，`tools/__init__.py` 还会公开 `ToolRegistry`。

### 测试和实验

| 文件 | 去这里做什么 |
| --- | --- |
| [`tests/test_packaging_certificate.py`](../tests/test_packaging_certificate.py) | 跑 B001 双版本、材料来源和构建回归 |
| [`tests/test_advanced_rules.py`](../tests/test_advanced_rules.py) | 给进阶规则补固定证据的边界和未知场景 |
| [`tests/test_agent_tools.py`](../tests/test_agent_tools.py) | 测工具替换、OCR 回退、HTTP 异常和用量报告 |
| [`tests/test_framework_interfaces.py`](../tests/test_framework_interfaces.py) · [`tests/test_evaluation_framework.py`](../tests/test_evaluation_framework.py) | 测工具和 Agent 注入、规则版本说明、评估插件与隔离 |
| [`experiments/structured_rules.py`](../experiments/structured_rules.py) | 跑公开开发集的新旧路线对照，或重放已保存的响应 |
| [`experiments/visual_holdout.py`](../experiments/visual_holdout.py) | 生成新材料版式，对比模型读图与代码判定效果 |

## 构建与审核

默认 `build` 离线构建规则产物。构建时可用 `--model` 覆盖配置，配置中没有模型时使用 `qwen3.7-flash`。

```bash
pack="${O2_PACK:-.}"
if [ -z "${O2_PACK:-}" ] && [ -d "O2_AI商品审核官_资料包/02_协议与评分/校验工具" ]; then
  pack="O2_AI商品审核官_资料包"
fi
python3 -m audit_agent build \
  --rules "$pack/04_最小对接样例/rules.jsonl" \
  --config "$pack/04_最小对接样例/config.json" \
  --out result/build-flash
```

在运行环境设置 `OPENAI_API_KEY` 后执行审核。`OPENAI_BASE_URL` 和 `QWEN_OCR_BASE_URL` 可覆盖默认千问网关。每次运行使用新的输出路径。

```bash
python3 -m audit_agent infer \
  --input "$pack/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts result/build-flash \
  --out result/predictions.jsonl
```

对直接审核的规则，默认 `--routing conservative` 只在规则选 `ocr` 时尝试文字审核。`--routing image` 使用原图，`--routing hybrid` 也会在 `conditional` 时尝试 OCR。没有预编译规则解读时，首次遇到规则才调用模型，缓存默认写在输出旁的 `.rule-memory/`，也可以用 `--memory-dir` 指定。

命令出现路径、配置或产物错误时，可以用 `python3 -m audit_agent --debug infer ...` 查看完整 traceback。单条任务的执行错误仍按比赛协议写入预测。

在 `build` 时加 `--compile-plans`，会调用模型解读走直接审核的规则版本，并把可用结果与提示词一起纳入哈希清单。解读失败的版本固定走原图，其失败原因随构建产物保留。构建目录旁会生成 `.build.jsonl` 和对应的 `.build.usage.json`、`.build.usage.jsonl`。

### 查看一次审核

| 文件 | 用途 |
| --- | --- |
| `predictions.jsonl` | 比赛协议结果，每条任务一行 |
| `predictions.jsonl.trace.jsonl` | 模型原始响应、解析后的取证、触发条款和结论 |
| `predictions.jsonl.memory.jsonl` | 规则缓存、分流、回退和接口原始事件 |
| `predictions.jsonl.usage.json` 和 `.usage.jsonl` | 分组汇总和逐次 API 明细，包含 token、缓存和接口延迟 |

按 `audit_unit_id` 查同一任务。用量覆盖千问 HTTP 请求，缺少网关用量的字段为 `null`。

## 独立评估

推理完成后，使用公开开发集参考做本地自评。插件各自在独立进程运行，接收 JSON 副本，报告超时、非法输出和对参数对象的改写。

```bash
python3 -m audit_agent evaluate --plugin quality \
  --inputs "$pack/03_公开开发集/inputs/audit_inputs.jsonl" \
  --outputs result/predictions.jsonl \
  --references "$pack/03_公开开发集/references/audit_gold.jsonl" \
  --out result/quality.json
```

`quality` 复用官方联合正确率与 Q。`evidence` 核对比赛证据格式、真实材料页、可比较的参考原文和标注框。自由表述、形状推断以及证据是否足以支持结论仍需复核。这里的结果是公开自评。插件时限由 `--plugin-timeout` 设定；网络和文件系统限制由部署环境配置。

## B001 双版本

B001 是官方给「可充电桌面灯包装型号与关联证明文件核验」分配的规则编号。两个版本的 SOP、阈值和判断逻辑都在 [`business_rules/packaging_certificate.py`](business_rules/packaging_certificate.py)。

新构建默认将 B001 3.0 和 3.1 放入结构化路线。程序先从申报判断适用性。适用且有材料时，调用多模态模型从原图提取事实，格式错误时重试一次。程序检查作废与冲突，执行同标签、100/80 mm 载体边界、型号和编号匹配、证明日期，并生成官方结果。仅依赖申报即可决定的任务可以离线运行。

产物在 `b001/3.0/` 和 `b001/3.1/` 分别保存 `sop.json` 与 `build_policy.json`，关联公开原文、模型、规则实现与运行依赖。结构化推理的 `b001_rule_engine` 轨迹包含原始事实、可读性状态、源材料页和条款结果。要复跑原直接审核基线，在构建配置加 `"b001_mode": "direct"` 并重新构建。

## 进阶规则的结构化审核

新构建默认启用 R001–R060 的全部进阶规则。每个版本在所属官方规则族的 `RULES` 中登记取证字段和判断函数，由 [catalog.py](business_rules/advanced/catalog.py) 汇总并检查重复。所有规则共用 `decide(task, facts) -> Check`。示例中的 R041 由模型抄写正反面重量和单位，再由 `decide_r041` 核对来源、换算和比较。

| 规则族 | 已结构化规则版本 | 实现 |
| --- | --- | --- |
| B001 | 3.0、3.1 | [包装标签与证明核验](business_rules/packaging_certificate.py) |
| F01 实拍证据完整性 | R001–R006 | [F01](business_rules/advanced/f01_photo_evidence.py) |
| F02 商品身份与型号 | R007–R012 | [F02](business_rules/advanced/f02_product_identity.py) |
| F03 字段完整性与格式 | R013–R018 | [F03](business_rules/advanced/f03_field_format.py) |
| F04 标签位置与载体 | R019–R024 | [F04](business_rules/advanced/f04_label_placement.py) |
| F05 图形与视觉关系 | R025–R030 | [F05](business_rules/advanced/f05_visual_relations.py) |
| F06 警示与说明内容 | R031–R036 | [F06](business_rules/advanced/f06_warning_content.py) |
| F07 参数与数值关系 | R037–R042 | [F07](business_rules/advanced/f07_numeric_relations.py) |
| F08 证明文件结构与时效 | R043–R048 | [F08](business_rules/advanced/f08_certificate_validity.py) |
| F09 跨材料关系核验 | R049–R054 | [F09](business_rules/advanced/f09_cross_material_checks.py) |
| F10 适用条件与规则边界 | R055–R060 | [F10](business_rules/advanced/f10_rule_applicability.py) |

`Rule.applicability` 在取证前判断适用性。仅凭申报或材料清单即可作出业务结论时，`Rule.precheck` 返回一个 `Check` 并记录 `advanced_precheck` 轨迹。多对象取证可用 `record_field`，每条记录的材料页须出现在该字段的引用中。

R023、R024、R027 和 R030 使用 [visual_measurement.py](tools/visual_measurement.py)。模型给出候选区域，Pillow 在原图上测量文字跨度、图形中心和像素高度。复杂背景、遮挡或依赖缺失导致无法可靠测量时返回未知。已有规则的其他取证流程仍可只用标准库。

在构建配置中可用 `advanced_structured_rules` 指定启用的版本，例如 `["R014@3.0", "R041@3.0"]`。空列表使进阶规则走直接审核。模型原始响应与解析后的事实分别记录在 `advanced_evidence`、`advanced_rule_engine` 阶段。

在构建配置中设 `"advanced_visual_relation_rules": "all"` 可对 12 条进阶规则启用视觉关系方案。也可指定子集，例如 `["R005@3.0"]`。模型直接判断两图是否属同一标签、固定件是否相连等局部关系，并记录材料与可见依据。程序继续处理适用性、材料范围和最终结论。此方案的模型回复记录为 `advanced_visual_relation`。[视觉关系规则](business_rules/advanced/visual_relationships.py) · [配对实验入口](../experiments/compare_visual_relationships.py)

## 修改和扩展

### 添加或替换工具

命令行默认从 [`cli.make_tools`](cli.py) 装配工具。现有三个接口如下。

| 工具名 | 参数 | 返回 |
| --- | --- | --- |
| `chat` | `content, *, model, uid, stage, json_format` | 模型响应字符串 |
| `ocr` | `image_uri, uid` | 含 `text` 的文字行列表 |
| `analyze_rule` | `rule, model, uid` | 通过 `rule_plan_cache.validate_plan` 的取证和分流计划 |

例如，同事实现了 `my_ocr(image_uri, uid)` 后，在 `make_tools` 中登记实现即可覆盖默认 OCR。

```python
tools = ToolRegistry.from_client(client).with_tool("ocr", my_ocr)
```

新增能力也用 `with_tool("工具名", 函数)` 登记，再在实际使用它的分支通过 `run.tools.call("工具名", ...)` 调用。实验可以用 `from audit_agent import AuditPipeline, ToolRegistry`，把注册表通过 `AuditPipeline(..., tools=tools)` 传入。测试示例覆盖了替换 OCR 和回退原图的全过程。 [工具测试](../tests/test_agent_tools.py)

需要报告错误或携带结构化结果的工具可以实现统一接口 `run(...) -> ToolResult`。注册表的 `run` 返回 `ToolResult`，`call` 获取成功值或传递原异常，旧的函数式工具也可直接注册。可用同样方式替换 `image_loader`。模型供应商只需提供相同的 `chat`、`ocr` 能力，再在装配时将聊天工具注入 `RuleInterpreter`。

### 添加一条规则

1. 在 [`business_rules/advanced/`](business_rules/advanced/) 按官方 `rule_family_id` 找文件。以 F03 的 `decide_r014` 或 F07 的 `decide_r041` 为样例，写一个只接收 `task`、`facts` 的判断函数。
2. 在该规则族的 `RULES` 登记 `编号@版本`、官方 `rule_text` 的 SHA-256、取证字段和函数。字段示例负责说明模型应该返回的数据形状。
3. 在 [`tests/test_advanced_rules.py`](../tests/test_advanced_rules.py) 补固定证据用例，用 `python3 -m unittest discover -s tests -v` 运行离线测试。
4. 用当前代码重新 `build`。规则和运行依赖都有哈希。历史产物可以用当时的源码重放。

### 添加 Agent、工作流或插件

- Agent 实现在 `agents/`，接收运行上下文和工具。用 `default_agents().with_entry("evidence", NewEvidenceAgent())` 替换默认取证，通过 `InferWorkflow(..., agents=...)` 或 `AuditPipeline(..., agents=...)` 注入。新任务使用独立名称，由对应工作流调用。
- 批量流程放在 `workflows/`，通过构造参数传入协议、工具或 Agent 注册表。CLI、未来的 Web 与 API 可以复用同一工作流。标注和反馈迭代在各自的协议落地后接独立入口。
- 新插件实现 `evaluate(inputs, outputs, references, context) -> dict`，在本地 JSON 文件的 `plugins` 中指定 `entry`、`version` 和 `enabled`，再用 `--plugin-config` 载入。插件报告携带与登记一致的 ID、版本和协议版本。

```json
{
  "plugins": {
    "quality": {"enabled": false},
    "review_evidence": {
      "entry": "audit_agent.plugins.evidence:evaluate",
      "version": "1.0",
      "enabled": true
    }
  }
}
```

### 内部数据和来源

一次推理批次共享 `RunContext.run_id`，每个任务有自己的 `task_id` 与 `trace_id`。加载产物时，`AuditPolicy` 校验 `RuleSpec` 与对应实现，对每个规则版本只生成一条运行时路线。旧的内存策略缺少 `RuleSpec` 时需要重新构建。业务规则使用 `Fact` 和 `Source` 保存原值、可读状态、材料 ID、源页与可选坐标。型号和数值的规则特定归一化在判断函数中执行。内部 `Decision` 分开保存执行状态、适用性、标签、证据和条款，官方协议转换器负责输出比赛字段。

### 调整提示词

进阶规则的取证说明在对应规则族的 `RULES`。B001、原图直接审核、规则解读和 OCR 的提示词在 [`agents/prompts.py`](agents/prompts.py)。改动后通过 `.trace.jsonl` 同时核对模型原始响应和程序判定。

实验入口在 [`experiments/`](../experiments/)，详细结果保存在本地 `result/`。第一阶段资料见 [现状审查](../docs/architecture/architecture_audit.md) 和 [迁移计划](../docs/architecture/migration_plan.md)。
