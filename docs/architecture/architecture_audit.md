# SHEIN O2 Agent 现状审查

这份记录描述系统化重构前的源码。工作区根目录包含自研 `audit_agent/`、`experiments/`、`tests/` 和说明文档。官方 `01_规则包/` 至 `04_最小对接样例/` 提供规则、协议、公开样本和独立示例。`result/` 保存运行记录和源码快照，`Qwen3.8-27B/` 是模型资源。本次将模型权重、图片、旧日志视为输入或历史运行证据，审查的程序边界是自研包及它直接依赖的官方接口。

## 当前架构

```mermaid
flowchart TD
  Entry["__main__.py"] --> CLI["cli.py 参数、工具装配、批量编排和报告"]
  CLI --> Store["io/rule_artifacts.py 规则装配与产物"]
  CLI --> Dispatch["workflows/audit_pipeline.py 单任务分流"]
  Dispatch --> Structured["workflows/structured_audit.py"]
  Dispatch --> Direct["workflows/direct_audit.py"]
  Structured --> Domain["business_rules/ 证据校验、B001、进阶规则"]
  Direct --> Cache["workflows/rule_plan_cache.py"]
  Structured --> Tools["tools/registry.py"]
  Direct --> Tools
  Store --> Tools
  Tools --> Qwen["tools/qwen_client.py"]
  Qwen --> Cache
  Qwen --> Prompts["workflows/review_prompts.py"]
  CLI --> IO["io/official_protocol.py 与 usage_report.py"]
  Dispatch --> IO
  Experiments["experiments/ 单独读取公开参考"] --> Dispatch
  Experiments --> Score["官方 quality.py"]
```

## 文件职责

| 文件 | 源码承担的职责 |
| --- | --- |
| `audit_agent/__init__.py`、`__main__.py` | 导出 `AuditPipeline` 和 `ToolRegistry`，启动 CLI |
| `cli.py` | 定义命令、装配千问、调用构建逻辑、验证整批输入、逐条推理和写日志 |
| `workflows/__init__.py`、`audit_pipeline.py` | 任务级 `AuditRun`、入口分流、原始响应与执行错误 |
| `workflows/structured_audit.py` | B001 和已迁移进阶规则共用的结构化审核流程。组织模型取证与重试，按规则调用判断函数，再组装结果和证据轨迹。B001 分支会先按申报核对适用性。 |
| `workflows/direct_audit.py` | 规则计划读取与按需解读、OCR 采集、原图审核、回退和输出转换 |
| `workflows/material_loader.py` | 校验数据根与符号链接，再读取 PNG/JPEG 和标记材料序号 |
| `workflows/review_prompts.py` | 冻结原图、OCR、B001 提示，组装直接审核的规则与申报 |
| `workflows/rule_plan_cache.py` | 规则解读提示与计划校验，内容寻址的文件缓存和锁 |
| `business_rules/__init__.py`、`packaging_certificate.py` | B001 双版本原文哈希、适用性、标签与证明关联、冲突和边界 |
| `business_rules/advanced_rule_checks.py` | 10 条进阶规则、带类型的取证字段、JSON 解码和版本登记 |
| `business_rules/evidence_schema.py` | `Fact`、`Source`、B001 证据集及状态与来源校验 |
| `business_rules/checks.py`、`comparisons.py` | 检查结果与优先级，文本、型号和公历日期共用函数 |
| `tools/__init__.py`、`registry.py` | 注册、替换、调用工具名，适配旧的客户端对象 |
| `tools/qwen_client.py` | 千问 HTTP、多模态对话、OCR 和规则解读，记录 API 事件 |
| `io/__init__.py`、`rule_artifacts.py` | 规则索引、提示与运行代码哈希、原子发布产物目录，运行前核对 |
| `io/official_protocol.py` | 官方工具只读加载、直接模型响应转换、JSON/JSONL 输出 |
| `io/usage_report.py` | 从原始 API 事件汇总 token、缓存、延迟和错误 |
| `tests/test_packaging_certificate.py` | B001 双版本、原文哈希、材料证据及 CLI 回归 |
| `tests/test_advanced_rules.py` | 进阶确定性边界及结构化审核的离线测试 |
| `tests/test_agent_tools.py` | 工具替换、OCR 回退、HTTP 模拟及用量报告 |
| `experiments/structured_rules.py` | 公开开发集分组对照与旧响应重放 |
| `experiments/visual_holdout.py` | 自建材料的直接审核、结构化审核与人工事实对照 |
| 官方 `04_最小对接样例/app.py`、`plugin_runner.py`、`plugins.py` | 示例五命令和插件进程接口，和自研入口独立 |

## 构建流程

```mermaid
flowchart LR
  CLI["build 读取规则 JSONL 与配置"] --> Key["校验 rule_id@版本和原文"]
  Key --> Policy["选择 B001／进阶结构化规则，冻结提示、模型和代码哈希"]
  Policy --> Opt{"--compile-plans"}
  Opt -->|启用| Analysis["工具解读直接审核规则，冻结计划与失败"]
  Opt -->|默认| Freeze["写临时产物与清单"]
  Analysis --> Freeze
  Freeze --> Seal["发布目录与版本"]
```

## 推理流程

```mermaid
flowchart LR
  Input["infer 读产物、校验任务和材料元数据"] --> Route["按规则版本分流"]
  Route -->|B001| Pre["先按申报确定适用性"]
  Pre -->|需要视觉| Facts["取证、校验来源与重试"]
  Route -->|进阶结构化| Facts
  Pre -->|元数据足够| Check["确定性检查"]
  Facts --> Check
  Route -->|直接审核| OCR["读规则计划，按需 OCR 或回看原图"]
  OCR --> Model["模型给出结论"]
  Check --> Contract["官方校验"]
  Model --> Contract
  Contract --> Out["预测、轨迹、事件、用量"]
```

## 依赖和协议

- 正常命令是 `python -m audit_agent build` 和 `infer`。模型默认 Flash，OCR 绑定千问接口。环境变量控制凭据和网关。默认构建可离线运行。
- 输入由官方 `contracts.py` 校验，字段包含任务和样本 ID、规则编号及版本、审核日、申报元数据和材料列表。媒体类型虽允许 PDF，当前图片工具只处理 PNG/JPEG。
- 推理输出版本遵循官方 1.3.1。合法业务结果需要适用性、审核标签和证据。执行错误有独立状态。缓存命中和技术输出写旁路日志。
- 官方样例的 `evaluate` 使用序列化副本和独立进程。自研实验目前直接导入官方 `quality.metric`。公开开发集参考只供独立评分，正式隐藏答案由组织方保留。
- `AuditPipeline` 可接收只实现部分工具的模拟客户端。已保存的 64 条公开任务和两条路线各 9 个自建任务可以用来验证同一模型响应下的行为。当前有 33 项离线测试。

## 主要问题

1. CLI 同时管理输入、工具、批量编排和报告，缺少可供其他界面调用的应用工作流。
2. 模型取证、模型审核和规则解读的输入输出有不同格式和重试职责，供应商类仍实现规则解读任务。
3. 直接审核、结构化进阶和 B001 在不同位置生成结果字典，规则版本说明也只有各分支自己的结构。
4. 工具注册接受可调用函数，缺少共同的返回对象。评估插件尚缺独立注册、运行和统一失败报告。
5. 日期、格式及来源校验已有复用点。重写规则引擎或强制全量改成通用规则语言会增加回归风险。

## 迁移判断

可直接保留的业务逻辑包括 B001 及十条进阶规则的判断函数、提示词原文、分流和回退条件、证据状态、官方工具与历史实验原始记录。需要拆开的部分是 CLI 内的批量工作流、供应商类内的规则解读，以及直接和结构化工作流中的模型任务。需要新增的边界是运行上下文与结果类型、统一工具接口、规则接口描述和独立评估执行器。

目标保留 `business_rules/`、`tools/`、`workflows/` 与 `io/`，引入有现成调用方的 `core/`、`agents/`、`contracts/`、`evaluation/` 和 `plugins/`。应用工作流可由 CLI 或其他入口直接组装。现有具名审核分支和公开协议保持兼容。迁移顺序、文件去向与风险见 [迁移计划](migration_plan.md)。
