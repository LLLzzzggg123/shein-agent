# SHEIN O2 商品审核 Agent

这是 SHEIN AI 创新挑战赛 O2「AI 商品审核官」的参赛项目。每条任务提供商品申报、图片材料和指定规则版本。Agent 结合公用总则和补充说明，输出审核结论、适用性、理由，以及可定位到材料和页码的证据。[赛事官网](https://careers.shein.cn/ai-challenge)

自研入口提供规则构建 `build`、批量审核 `infer` 和本地自评 `evaluate`。官方规则文件有 **61 个业务规则编号、62 个规则版本**，包括 B001 包装标签与证明核验的 3.0、3.1 两个版本和 R001–R060。公开开发集覆盖其中 **11 个业务规则、12 个规则版本**。默认启用全部 **62 个规则版本**的结构化路线。需要对照实验时，可在构建配置里选定哪些规则走结构化路线。

## 官方资料与自研工作

| 来源 | 目录 | 内容 |
| --- | --- | --- |
| 官方资料 | `01_规则包/` | 规则正文、总则、版本差异和补充说明 |
| 官方资料 | `02_协议与评分/` | 输入输出协议、公开评分口径和校验工具 |
| 官方资料 | `03_公开开发集/` | 64 条审核任务、材料图片、参考答案和逐例讲解 |
| 官方资料 | `04_最小对接样例/` | 主办方给出的最小运行样例，用于早期基线对照 |
| 自研代码 | [`audit_agent/`](audit_agent/) | 构建、审核和评估框架，结构化证据、规则函数、提示词、OCR 分流和工具接入 |
| 自研产品 | [`audit_product/`](audit_product/) | Streamlit 审核工作台，支持规则导入、批量构建与审核、证据复核、版本切换与回滚、插件评估和导出 |
| 自研实验 | [`experiments/`](experiments/) · [`tests/`](tests/) | 开发集对照、自建材料版式试验、规则边界和流程回归 |

官方目录沿用原资料包的结构。单独检出代码时，可从本地解压的资料包读取。官方资料、原始日志、运行产物、本地模型权重和 `.env` 凭据文件已列入 [`.gitignore`](.gitignore)。

## 启动审核工作台

需要 Linux、Python 3.10+。把官方资料包中的 `01_规则包/`、`02_协议与评分/`、`03_公开开发集/`、`04_最小对接样例/` 放在仓库根目录，然后运行以下命令。

```bash
python -m pip install -r audit_product/requirements.txt
./scripts/run_demo.sh
```

在浏览器打开 `http://127.0.0.1:8502`。演示模式用仓库内的公开开发集历史预测回放，模型 API 调用为 0。规则构建、版本操作和评估在本地执行。状态库默认在 `var/product/`，批次、产物与导出保存在库旁。

配置千问密钥后可用 `./scripts/run_live.sh` 启动实时审核。启动配置、各页面操作步骤和离线测试命令见[工作台说明](audit_product/README.md)。

## Agent 架构

正常运行先用 `build` 准备规则产物，再用 `infer` 逐条审核，最后按需执行 `evaluate`。想跟踪一条任务时，从 `workflows/audit_pipeline.py` 的 `AuditPipeline.audit()` 开始看。

流程中的 `[API]` 标记对外模型请求。未标记的加载、分发、校验、判定和写文件步骤在本地执行。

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

### 1. 构建规则产物

`build` 读取 `rules.jsonl` 和 `config.json`，按 `规则编号@版本` 建索引，把规则正文、总则、补充说明、模型配置和提示词写进 `engine/policy.json`。版本和哈希写进 `artifact_manifest.json`，B001 两个版本各有一份 SOP。默认离线构建。加 `--compile-plans` 时会调用模型，提前为直接审核的规则生成取证和分流计划。更改结构化规则、提示词或运行代码后，用当前代码重新构建产物。[构建工作流](audit_agent/workflows/build.py) · [产物读写](audit_agent/io/rule_artifacts.py)

### 2. 按规则版本逐条审核

`infer` 加载规则产物和 `audit_inputs.jsonl`，核对产物哈希与任务格式，再逐条调用 `AuditPipeline.audit()`。任务带有 `rule_id` 和 `rule_version`，例如 `R041@3.0`。`AuditPolicy` 在加载时为每个规则版本绑定唯一的执行路线，`AuditPipeline` 用任务的规则键查表分发。[批量推理](audit_agent/workflows/infer.py) · [策略校验](audit_agent/business_rules/audit_policy.py) · [单条任务分发](audit_agent/workflows/audit_pipeline.py)

#### 结构化审核 · 模型取证，代码判定

默认覆盖 B001 两个版本和全部 60 条进阶规则。程序先判断可由申报和材料清单确定的适用性、冲突或缺件，在需要图片事实时调用模型。**`EvidenceAgent.extract()` 把该任务的原图和取证要求合在一次多模态 API 请求中**，默认模型是 `qwen3.7-flash`。取证回复格式错误时默认再请求一次。模型返回的事实、可读状态和材料来源由程序校验，随后对应的规则函数在本地给出结论。[结构化工作流](audit_agent/workflows/structured_audit.py) · [取证 Agent](audit_agent/agents/evidence_agent.py)

以 R041 正背面重量为例，模型分别读出两面的数值、单位和出处。`decide_r041()` 核对来源、把读数换算成克，再比较差值是否超过较大重量的 1%。确认缺少标称重量和重量读不清会走不同的判定分支。[R041 判断函数](audit_agent/business_rules/advanced/f07_numeric_relations.py#L32)

#### 直接审核 · 原图或 OCR，模型判定

在构建配置中指定 `advanced_structured_rules` 列表时，列表以外的进阶规则走这条路线。**规则解读的 API 调用在 `RuleInterpreter.interpret()`**。使用普通构建产物且需要分流时，先查 `.rule-memory/`，未命中才调用模型解读规则原文、总则和补充说明。解读结构不合格时可再请求一次。预编译产物在推理时直接读冻结计划，预编译解读失败的版本走原图。缓存命中或读取冻结计划时，规则解读这一步调用 0 次 API。[直接审核流程](audit_agent/workflows/direct_audit.py) · [规则缓存](audit_agent/workflows/rule_plan_cache.py) · [规则解读](audit_agent/agents/rule_interpreter.py)

- **原图审核。** `AuditAgent.ask_image()` 发起一次多模态 API 请求，把规则、商品申报和该任务的全部图片交给模型。回复解析或协议校验失败时，可再请求一次。
- **OCR 转录。** 默认 `conservative` 只在计划明确选 `ocr` 时调用 `QwenClient.read_image()`，每张图片单独请求一次 `qwen3.5-ocr`。全部 OCR 结果非空后，`AuditAgent.ask_ocr()` 再发一次审核模型请求，同步判断文字证据是否够用并给出结论。
- **原图回退。** OCR 失败或结果为空时，直接转原图审核。文字审核要求看图、输出校验失败，或在已适用的情况下仍给出 `ambiguous` 时，也会再发一次原图审核请求。

**按规则版本选执行路线**发生在 `AuditPipeline`。**选原图或 OCR**发生在直接审核分支内部。`--routing image` 跳过直接审核的规则解读和 OCR 分流。[直接审核 Agent](audit_agent/agents/audit_agent.py)

例如，规则计划已缓存、任务有两张图，两次 OCR 都成功且文字能支持结论时，共 **3 次 API 请求**，即两次 OCR 和一次文字审核。若文字审核随后要求看图，再加一次原图请求。这里按首次输出校验通过计算。

### 3. 输出预测、轨迹和用量

两条路线都生成内部 `Decision`。产出的业务结论经官方协议校验，单条任务的执行异常记录为 `error`。批次结束后，`infer.py` 写出预测、证据轨迹和运行事件，文件名见下方「本地运行」。[协议转换](audit_agent/contracts/official_protocol.py) · [批次落盘](audit_agent/workflows/infer.py#L39)

默认客户端的实际 HTTP 请求统一由 `tools/qwen_client.py` 的 `QwenClient.post()` 发出。它记录请求阶段、耗时和网关返回的用量。原来的 `audit_agent/usage.py` 在重构后移到了 `io/usage_report.py`，其中的 `UsageMeter` 在批次结束时写入 `.usage.json` 汇总和 `.usage.jsonl` 逐次明细。`build --compile-plans` 也使用这套统计。[API 请求与事件](audit_agent/tools/qwen_client.py#L36) · [用量统计](audit_agent/io/usage_report.py)

### 4. 可选本地自评

`evaluate` 读取任务、预测和公开参考答案，在独立进程运行插件。`quality` 复用官方公开质量口径计算联合正确率和 Q。`evidence` 检查引用材料、源页和可核对的证据。[评估工作流](audit_agent/workflows/evaluate.py) · [评估插件](audit_agent/plugins/)

## 本地运行

需要 Linux、Python 3.10+ 和官方资料包。默认用 `qwen3.7-flash` 取证及审核，`qwen3.5-ocr` 转录文字。运行云端推理前，将千问密钥设为环境变量 `OPENAI_API_KEY`，也可按 `.env.example` 在仓库根目录配置 `.env`。已有的环境变量优先。换网关时可分别设置 `OPENAI_BASE_URL` 和 `QWEN_OCR_BASE_URL`。[配置模板](.env.example)

从项目根目录运行。如果官方目录就在仓库根目录，沿用 `O2_PACK="$PWD"`；如果像当前工作区一样放在 `O2_AI商品审核官_资料包/` 下，则使用 `O2_PACK="$PWD/O2_AI商品审核官_资料包"`。

```bash
O2_PACK="$PWD"
export O2_PROTOCOL_DIR="$O2_PACK/02_协议与评分/校验工具"

mkdir -p result
run_dir=$(mktemp -d result/flash-XXXXXX)

python3 -m audit_agent build \
  --rules "$O2_PACK/04_最小对接样例/rules.jsonl" \
  --config "$O2_PACK/04_最小对接样例/config.json" \
  --model qwen3.7-flash \
  --out "$run_dir/build"

read -rsp "千问 API 密钥: " OPENAI_API_KEY
printf '\n'
export OPENAI_API_KEY

python3 -m audit_agent infer \
  --input "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --artifacts "$run_dir/build" \
  --out "$run_dir/predictions.jsonl"

python3 -m audit_agent evaluate --plugin quality \
  --inputs "$O2_PACK/03_公开开发集/inputs/audit_inputs.jsonl" \
  --outputs "$run_dir/predictions.jsonl" \
  --references "$O2_PACK/03_公开开发集/references/audit_gold.jsonl" \
  --out "$run_dir/quality.json"
```

结果保存在该次运行的 `result/flash-*/` 下。按 `audit_unit_id` 可串起同一任务的预测、证据和调用。

| 文件 | 内容 |
| --- | --- |
| `predictions.jsonl` | 符合比赛协议的审核结果 |
| `predictions.jsonl.trace.jsonl` | 模型响应和结构化审核的事实、材料页与条款轨迹 |
| `predictions.jsonl.memory.jsonl` | 规则缓存、路由、回退和 API 事件 |
| `predictions.jsonl.usage.json` 与 `.usage.jsonl` | 用量汇总和逐次请求明细，记录网关返回的 token 与接口耗时 |
| `quality.json` | 公开自评报告 |

终端也会打印调用次数、token 和报告路径。[API 用量与缓存报告说明](docs/usage-reporting.md)

命令级异常可加 `--debug` 查看完整 traceback，例如 `python3 -m audit_agent --debug infer ...`。有官方资料时，可用 `python3 -m unittest discover -s tests -v` 运行离线测试。

## 继续开发

| 想修改什么 | 从哪里入手 |
| --- | --- |
| 修改现有结构化规则 | 按下方规则索引找到取证定义和判断函数，再补相应的边界测试。 |
| 将进阶规则接入结构化审核 | 在 [`business_rules/advanced/`](audit_agent/business_rules/advanced/) 找到 F01–F10 对应的规则族，登记规则版本、原文摘要、取证字段和判断函数，再补固定事实的测试。 |
| 改提示词 | B001、直接审核、规则解读和 OCR 的通用提示词在 [`agents/prompts.py`](audit_agent/agents/prompts.py)。进阶规则的取证字段和提示随各自规则族登记。 |
| 换模型客户端、OCR 或图片加载器 | CLI 默认装配在 [`cli.py`](audit_agent/cli.py)。用 [`ToolRegistry.with_tool()`](audit_agent/tools/registry.py) 替换工具，或通过构造参数给工作流注入实现。 |
| 替换取证 Agent 或新增评估插件 | 取证与审核的模型接口在 [`agents/`](audit_agent/agents/)，评估接口与注册在 [`plugins/`](audit_agent/plugins/)。 |

### 已实现的结构化规则

每条任务按指定的规则编号和版本独立审核。公用部分是官方《规则总则》和补充说明。官方评分把 B001 双版本放在基础闭环模块，R001–R060 放在进阶模块。下表按规则族列出结构化判定的代码入口。

| 规则族 | 已结构化规则版本 | 实现 |
| --- | --- | --- |
| B001 | 3.0、3.1 | [包装标签与证明核验](audit_agent/business_rules/packaging_certificate.py) |
| F01 实拍证据完整性 | R001–R006 | [F01](audit_agent/business_rules/advanced/f01_photo_evidence.py) |
| F02 商品身份与型号 | R007、R008、R009、R010、R011、R012 | [F02](audit_agent/business_rules/advanced/f02_product_identity.py) |
| F03 字段完整性与格式 | R013、R014、R015、R016、R017、R018 | [F03](audit_agent/business_rules/advanced/f03_field_format.py) |
| F04 标签位置与载体 | R019–R024 | [F04](audit_agent/business_rules/advanced/f04_label_placement.py) |
| F05 图形与视觉关系 | R025–R030 | [F05](audit_agent/business_rules/advanced/f05_visual_relations.py) |
| F06 警示与说明内容 | R031、R032、R033、R034、R035、R036 | [F06](audit_agent/business_rules/advanced/f06_warning_content.py) |
| F07 参数与数值关系 | R037、R038、R039、R040、R041、R042 | [F07](audit_agent/business_rules/advanced/f07_numeric_relations.py) |
| F08 证明文件结构与时效 | R043、R044、R045、R046、R047、R048 | [F08](audit_agent/business_rules/advanced/f08_certificate_validity.py) |
| F09 跨材料关系核验 | R049–R054 | [F09](audit_agent/business_rules/advanced/f09_cross_material_checks.py) |
| F10 适用条件与规则边界 | R055–R060 | [F10](audit_agent/business_rules/advanced/f10_rule_applicability.py) |

带条件适用性的规则可用 `Rule.applicability` 在取证前处理不适用或适用性未知。`Rule.precheck` 可处理申报或材料清单足以给出结论的情况，例如 R059 的同级冲突。R023、R024、R027 和 R030 的图像位置和尺寸测量使用 Pillow。没装 Pillow 或目标无法稳定测量时，相关几何证据保留未知。

逐文件索引、工具参数与插件示例见 [Agent 开发指南](audit_agent/README.md)。

## 实验摘要

除注明样本范围外，下表使用同一批 64 条公开开发任务。联合正确要求预测合法，且结论和适用性同时正确。表中的 Q 是公开质量指标，正式评测使用主办方的隐藏任务和验收口径。

| 实验 | 改了什么 | 结果 |
| --- | --- | --- |
| 官方样例基线 | 用官方入口直接审核原图，比较 Max 和 Flash | Max 两轮 **49/64、48/64**，Flash **38/64** |
| 原图与 OCR 小样本 | 8 条上对比原图、纯 OCR、原图加 OCR | 分别为 **6/8、4/8、5/8** |
| 原图与 OCR 全量 | 用 Flash 将三种输入方式扩到 64 条 | 分别为 **38/64、29/64、35/64**。纯 OCR 容易丢掉边界和空间关系 |
| 规则记忆与首版分流 | 按规则版本复用证据要求与路线计划 | 两条联通测试只解读一次。全量 44 条命中缓存，答对 **36/64** |
| 规则解读与原图回退 | 先列决定性证据，文字不足时回看原图 | 整体 **37/64**，R050 从 **3/8** 到 **6/8** |
| 四阶段提示与证据输出 | 调整规则解读、OCR、文字审核和原图审核，改用材料序号引用 | 第一轮原图、混合、保守分流为 **41/64、43/64、41/64**。第二轮原图 **45/64**，保守分流 **50/64，Q=0.8007** |
| OCR 提示的单项对照 | 要求保留原文，遮挡时不补全 | 对照的 8 张图输出文字一致，未观察到转录收益 |
| 自研入口复测 | 用相同模型和保守分流复跑 | **48/64，Q=0.7673**，2 条执行错误，0 条非法或缺失预测 |
| 结构化规则对照 | 44 条进阶任务重新取证，20 条 B001 复用基线取证 | 基线 **51/64**，候选 **57/64**。使用归档证据调试并离线重放后为 **61/64，Q=0.9556** |
| F08 证明规则扩展 | 新增 R043–R047 五条结构化规则，补固定事实和管线测试 | 公开集无对应任务；结构化 17/62 个版本 |
| F02/F03/F06/F07 规则扩展 | 新增 20 条纯文本、格式、数值和条件规则，补 applicability 框架 | 公开集无对应任务；75 项离线测试通过；结构化 37/62（[记录](docs/iterations/2026-11-30-f02-f07-rules.md)） |
| 新材料版式试验 | 自建 9 条视觉任务，对比直接审核、模型取证后代码判定、人工预标事实后代码判定 | 分别为 **4/9、6/9、8/9**。模型取证和判断函数各自还有误差 |

回归测试使用归档响应重放了公开集 64 条，以及自建 9 条样本的两条审核路线。重放的模型请求、审核结论和关键轨迹与架构整理前一致。F02/F03/F06/F07 新增规则没有公开任务，验证来自固定事实测试和 mock 管线，不能代表隐藏集准确率。实验入口见 [`experiments/`](experiments/)，逐题结果与 API 明细保存在本地 `result/`。
