# SHEIN O2 商品审核 Agent

SHEIN AI 创新挑战赛 O2「AI 商品审核官」参赛项目：给定商品申报、图片材料和规则版本，Agent 输出审核结论、适用性、理由及可定位到材料页码的证据。官方规则共 61 个业务规则编号、62 个版本（B001 3.0/3.1 与 R001–R060），默认路线由模型读原图提取证据、本地规则函数判定。项目包含 Python 审核 Agent（`audit_agent/`）和 Streamlit 工作台（`audit_product/`）。[赛事官网](https://careers.shein.cn/ai-challenge)
## 总体路线
```text
    商品申报 + 包装图片 + 证明文件 + 业务规则
                         │
                         ▼
                规则构建与版本管理层
            SOP / Policy / SHA-256 / Artifact
                         │
                         ▼
                  Agent 工作流编排层
            规则路由 / Agent 注册 / 上下文管理
                         │
                ┌────────┴────────┐
                ▼                 ▼
           结构化审核路线       直接审核路线
           （默认路线）         （可配置）
                │                 │
           VLM 证据提取       规则解读与缓存
                │                 │
           证据 Schema        OCR / 原图审核
           校验与重试          原图回退
                │                 │
           确定性规则引擎         │
                └────────┬────────┘
                         ▼
                   审核结果与证据链
             结论 / 适用性 / 理由 / 材料页码
                         │
                         ▼
                 评估、复核与版本管理
            Quality / Evidence / Gate / Rollback
```
## 目录结构

```text
├── audit_agent/            # 审核 Agent：构建、推理、评估 CLI
├── audit_product/          # Streamlit 工作台：规则导入、构建、审核、证据复核、导出、版本管理
│   └── demo_data/          # 随仓库发布的离线演示回放
├── experiments/            # 实验入口：全量对照、结构化规则与视觉版式试验
├── tests/                  # Agent 离线回归测试
├── scripts/                # bootstrap / run_demo / run_live / verify_live / install_locked
└── docs/                   # 部署、规则、验收和开发文档
```

官方开发集 64 条任务覆盖 B001 两版本与 10 条进阶规则；自建合成集 200 条覆盖其余 50 条（每规则 4 样本、100 个对照组，位于本地 `result/synthetic-advanced/combined/`）。

## 快速开始

在项目根目录执行。官方资料包需单独取得，`O2_PACK` 指向包含 `01_规则包/` 至 `04_最小对接样例/` 的目录。

```bash
./scripts/bootstrap_fresh.sh --venv
source .venv/bin/activate
export O2_PACK="/path/to/O2_AI商品审核官_资料包"
./scripts/run_demo.sh
```

打开浏览器访问 `http://127.0.0.1:8502`。演示回放无需密钥。实时审核需先配置千问密钥，再运行 `./scripts/run_live.sh`。安装条件、环境变量和密钥池配置见 [部署与运行指南](docs/PORTING.md)。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/PORTING.md](docs/PORTING.md) | 全新环境部署、密钥配置、自检、故障排查、环境变量 |
| [docs/SUBMISSION_CHECKLIST.md](docs/SUBMISSION_CHECKLIST.md) | 赛题交付清单与 P-TASK 逐项映射 |
| [docs/验收记录.md](docs/验收记录.md) | 工作台七轮验收的结论与关键数据 |
| [docs/sop/](docs/sop/) | B001 3.0/3.1 双版本 SOP 与建设 policy |
| [docs/ledger/60条建设台账.md](docs/ledger/60条建设台账.md) | R001–R060 逐条代码位置、测试覆盖、已知边界 |
| [总体方案.MD](总体方案.MD) | 路线分析、实跑错误归因与冲刺开发总方案 |
| [audit_agent/README.md](audit_agent/README.md) | Agent 逐文件开发指南 |
| [audit_product/README.md](audit_product/README.md) | 工作台操作说明与评委 8 步演示 |

## 赛题交付物对应

完整对照（含 §3.1–3.4 逐项映射）见 [SUBMISSION_CHECKLIST.md](docs/SUBMISSION_CHECKLIST.md)。

| 赛题要求 | 位置 |
| --- | --- |
| 源码 | `audit_agent/`、`audit_product/` |
| 可操作产品 | `audit_product/app.py`（Streamlit） |
| 依赖锁定 / 安装脚本 | `audit_product/requirements.lock`、`scripts/install_locked.sh` |
| 运行说明 | [docs/PORTING.md](docs/PORTING.md) |
| B001 双版本 SOP / policy | `docs/sop/` |
| 60 条建设台账 | `docs/ledger/60条建设台账.md` |
| 评估插件 | `audit_agent/plugins/`、`audit_agent/evaluation/` |
| 连通自检 | `scripts/verify_live.py` |

## 发布范围

`agent-framework` 提供 `build`、`infer`、`evaluate` 和工作台，包含演示回放与 [.env 配置模板](.env.example)。标注、反馈迭代、资源报告 CLI 和增量构建的本地开发状态见 [总体方案](总体方案.MD#截至-2026-12-08-的交付状态)。

## 实验结果摘要

全量对照使用 `qwen3.7-flash`，默认结构化路线 OCR 调用为 0。联合正确要求输出合法、标签与适用性同时正确，执行错误保留在分母。

| 全量实验 | 官方开发集 64 条 | 自建合成集 200 条 |
| --- | ---: | ---: |
| 12 月 1 日默认结构化 | **59/64（92.19%）** | **192/200（96.00%）** |
| 12 月 1 日视觉关系对照 | 58/64（90.63%） | 191/200（95.50%） |
| 12 月 8 日默认结构化复测 | **56/64（87.50%）** | **184/200（92.00%）** |
| 12 月 8 日视觉关系复测 | 54/64（84.38%） | 182/200（91.00%） |

12 月 8 日复测在启用网络重试前完成，默认路线有 13 条请求无可用响应；只比较两轮均无网络故障的题目则官方集 **56/60**、合成集 **183/190**，逐题对错一致。加入重试后两条原失败官方题均恢复正确。首轮全量记录（本地 `result/visual-relationship-comparison/summary.json`） · 复测逐题记录（本地 `result/full-flash-20261208-bzbIaL/rerun-comparison.json`） · 错误归因见 [总体方案](总体方案.MD#三实跑结果与错误归因)。

从直接审核到结构化审核的演进对照（默认官方 64 条，注明范围的按各自样本计）：

| 实验 | 改了什么 | 结果 |
| --- | --- | --- |
| 官方样例基线 | 官方入口直接审核原图，Max 与 Flash | Max 两轮 **49/64、48/64**，Flash **38/64** |
| 原图与 OCR | 三种输入方式扩到 64 条 | 分别 **38/64、29/64、35/64**；纯 OCR 丢边界与空间关系 |
| 规则记忆与首版分流 | 按规则版本复用证据要求与路线计划 | 全量 44 条命中缓存，答对 **36/64** |
| 规则解读与原图回退 | 先列决定性证据，文字不足回看原图 | 整体 **37/64**，R050 从 **3/8** 到 **6/8** |
| 四阶段提示与证据输出 | 材料序号引用等提示改造 | 保守分流 **50/64，Q=0.8007** |
| 自研入口复测 | 相同模型与保守分流复跑 | **48/64，Q=0.7673** |
| 结构化规则对照 | 44 条进阶重新取证，20 条 B001 复用基线取证 | 基线 **51/64**，候选 **57/64**；归档证据离线重放 **61/64，Q=0.9556** |
| 新材料版式试验 | 自建 9 条视觉任务，三种判定方式对照（数据本地 `result/visual-holdout-02/`） | **4/9、6/9、8/9**，模型取证和判断函数各自仍有误差 |

历史 **61/64** 是使用已保存证据的调试重放分数。上表全量实跑为开发自测，正式隐藏集表现待评测。实验入口见 [`experiments/`](experiments/)，逐题结果和 API 明细保存在本地 `result/`。
