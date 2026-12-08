# 提交清单

**生成日期**: 2026-12-07\
**参考**: 官方资料 `学生赛题说明.md` §3 交付范围

---

表中 `result/` 路径为本地开发实测产物。工作台自检口径见 [验收记录](验收记录.md)，正式验收以主办方实际操作为准。

## 状态说明

| 符号 | 含义 |
|------|------|
| ✓ | 已完成，可交付 |
| △ | 部分完成或有依赖待确认 |
| ✗ | 未完成或不在本任务范围 |

---

## 交付清单

| 赛题要求 | 仓库路径 | 状态 | 备注 |
|----------|----------|:----:|------|
| **源码** | `audit_agent/`、`audit_product/` | ✓ | Agent 与工作台完整实现 |
| **可操作产品** | `audit_product/app.py` | ✓ | Streamlit 工作台，详见 [audit_product/README.md](../audit_product/README.md) |
| **依赖锁定** | `audit_product/requirements.lock` | ✓ | 基于 conda base Python 3.13.5 生成 |
| **运行说明** | `docs/PORTING.md` | ✓ | 环境要求、安装、密钥、启动、自检、故障排查 |
| **模型配置** | [部署指南](PORTING.md#环境变量参考) | ✓ | qwen3.7-flash、qwen3.5-ocr、网关地址 |
| **B001 两版本 SOP** | `docs/sop/B001-3.0-SOP.md`、`B001-3.1-SOP.md` | ✓ | 逐项对照代码实现，文码一致 |
| **B001 policy** | `docs/sop/policy.md` | ✓ | 数据、能力选择、评估门槛、版本、回滚 |
| **60 条建设台账** | `docs/ledger/60条建设台账.md` | ✓ | R001-R060，含代码位置、测试覆盖、已知边界 |
| **可执行产物** | `result/live6-test/artifact/` | ✓ | 实测构建产物目录，含 B001 版本化 SOP 与策略 |
| **轨迹** | `result/live6-test/predictions.jsonl.trace.jsonl` 等 | ✓ | 模型原始响应、取证、条款结果，各实验目录同格式 |
| **标注输出** | `result/live6-test/annotations.jsonl` | △ | 本地格式走查，区域质量待验收 |
| **资源报告** | `docs/resource_report.example.md` | △ | 实测数据待现场补充，正式费用由组织方记录 |
| **评估插件** | `audit_agent/plugins/`、`audit_agent/evaluation/` | ✓ | quality、evidence 插件 |
| **安装脚本** | `scripts/install_locked.sh` | ✓ | 依赖锁定复现安装 |
| **连通自检** | `scripts/verify_live.py` | ✓ | 端到端验证脚本 |

---

## 赛题 §3 逐项映射

### 3.1 命令适配器

| 命令 | 实现位置 | 状态 |
|------|----------|:----:|
| `build` | `audit_agent/cli.py`、`workflows/build.py` | ✓ |
| `infer` | `audit_agent/cli.py`、`workflows/infer.py` | ✓ |
| `annotate` | 本地开发入口；GitHub 分支仍待接入 | △ |
| `iterate` | 工作台可比较和切换已登记产物；CLI 候选构建待验收 | △ |
| `evaluate` | `audit_agent/cli.py`、`workflows/evaluate.py` | ✓ |

### 3.2 输出协议

| 要求 | 实现 | 状态 |
|------|------|:----:|
| 协议 1.3.1 | `contracts/official_protocol.py` | ✓ |
| `output.schema.json` | 赛题提供，本包校验 | ✓ |
| `cost_units` 允许 null | 实现支持 | ✓ |

### 3.3 评估插件

| 插件 | 位置 | 状态 |
|------|------|:----:|
| 结论质量 (quality) | `plugins/quality.py` | ✓ |
| 证据依据 (evidence) | `plugins/evidence.py` | ✓ |
| 版本比较 | `evaluation/metrics.py` | ✓ |
| 异常隔离 | `evaluation/runner.py` | ✓ |
| 只读输入 | 插件接收 JSON 副本 | ✓ |

### 3.4 产品验收任务 (P-TASK-01 至 16)

详见 [audit_product/README.md](../audit_product/README.md#评委演示) 8 步演示。

| 任务 | 入口 | 状态 |
|------|------|:----:|
| P-TASK-01 导入全部规则 | 规则中心 | ✓ |
| P-TASK-02 重复导入 | 规则中心 | ✓ |
| P-TASK-03 异常导入定位 | 规则中心 → 导入记录 | ✓ |
| P-TASK-04 单条真实构建 | 构建中心 | ✓ |
| P-TASK-05 批量状态可核对 | 构建中心 → 批次状态 | ✓ |
| P-TASK-06 失败过滤 | 构建中心 → 失败筛选 | ✓ |
| P-TASK-07 证据定位 | 审核工作台；公开参考可显示合法区域，审核生成区域待复验 | △ |
| P-TASK-08 规则原文追溯 | 审核工作台 → 技术细节 | ✓ |
| P-TASK-09 结果对比 | 版本中心 | ✓ |
| P-TASK-10 重试幂等 | 构建中心 → 重试所选 | ✓ |
| P-TASK-11 中断恢复 | 重启自动续跑 | ✓ |
| P-TASK-12 结果导出 | 审核工作台 → 导出 | ✓ |
| P-TASK-13 候选激活 | 版本中心 → 激活 | ✓ |
| P-TASK-14 版本回滚 | 版本中心 → 回滚 | ✓ |
| P-TASK-15 插件配置 | 评估与插件 | ✓ |
| P-TASK-16 界面重启持久化 | 重启自检 | ✓ |

---

## 缺口与归属

| 缺口 | 归属 | 说明 |
|------|------|------|
| 正式资源费用数字 | 组织方 | 赛题 §6 明确费用由组织方记录 |
| 隐藏集实测数据 | 现场 | 待正式评测环境补充 |
| 容器镜像摘要 | 部署环境 | 待确定容器化方案 |
| PDF 页预览 | 后续迭代 | `annotate` 命令待接入 |

---

## 相关文档

- [PORTING.md](PORTING.md) - 全新环境部署与运行指南（含原 RUNBOOK 与移植性审计内容）
- [B001-3.0-SOP.md](sop/B001-3.0-SOP.md) - 基础规则 3.0 版本
- [B001-3.1-SOP.md](sop/B001-3.1-SOP.md) - 基础规则 3.1 版本
- [policy.md](sop/policy.md) - 建设 Policy
- [60条建设台账.md](ledger/60条建设台账.md) - 进阶规则台账
- [resource_report.example.md](resource_report.example.md) - 资源报告示例
