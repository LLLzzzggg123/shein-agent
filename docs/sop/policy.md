# 审核建设 Policy

**文档定位**: 数据、能力选择、评估门槛、版本和回滚策略，独立于判定 SOP。选择性重建、候选反馈与保护集要求作为交付门槛，进度见 [总体方案](../../总体方案.MD#截至-2026-12-08-的交付状态)。\
**对应代码**: [`audit_agent/business_rules/audit_policy.py`](../../audit_agent/business_rules/audit_policy.py)\
**参考 SOP**: [B001-3.0-SOP.md](B001-3.0-SOP.md) · [B001-3.1-SOP.md](B001-3.1-SOP.md)

---

## 1. 与 SOP 的分离原则

| 层面 | SOP（判定） | Policy（建设） |
|------|-------------|----------------|
| 职责 | 描述规则如何判定 pass/reject/ambiguous | 描述如何构建、冻结、验证和部署规则产物 |
| 变更触发 | 规则原文修改 | 模型/工具/评估门槛/版本策略变化 |
| 数据依赖 | 当前审核单元输入 | 构建配置、产物哈希、回归集 |
| 回滚依据 | 无 | 新增错误或执行故障 |

**代码实现**: `AuditPolicy` 类将 `rules`（原文）、`prompts`（提示词）、`model`（模型配置）与 `artifact_version`（产物版本）分开存储，不修改 SOP 判定逻辑。

---

## 2. 数据策略

### 2.1 数据来源

| 数据类型 | 来源 | 用途 |
|----------|------|------|
| 规则原文 | `01_规则包/*.md` | 构建 SOP、校验 SHA-256 |
| 公开开发集 | `03_公开开发集/` | 回归测试、能力验证 |
| 审核输入 | `audit_inputs.jsonl` | 推理执行 |
| 参考标签 | `audit_gold.jsonl` | 本地自评（非正式评分） |

### 2.2 数据隔离

- 推理进程**只读**输入文件，不修改原始材料
- 评估插件接收 JSON 副本，不直接读取输入文件
- 保护集和 final 标签**不向参赛程序开放**

### 2.3 数据校验

- 规则原文 SHA-256 与 `_VERSIONS` 字典逐项核对
- 产物加载时 `AuditPolicy.from_record` 校验 `rule_specs` 与实现一致
- 不一致时抛出 `ValueError`，阻止使用过期产物

---

## 3. 能力选择策略

### 3.1 原子能力

B001 结构化路线使用以下原子能力（代码位置：`packaging_certificate.py:59-60`）：

| 能力 | 实现位置 | 复用范围 |
|------|----------|----------|
| normalize_text | `comparisons.py` | B001、R001-R060 |
| normalize_model | `comparisons.py` | B001、R007-R012 |
| parse_date | `comparisons.py` | B001、R014、R017、R042-R044 |
| exact_threshold | `packaging_certificate.py` | B001 双版本 |
| material_conflict | `packaging_certificate.py` | B001 |
| cross_material_match | `packaging_certificate.py` | B001、R049-R054 |
| decision_resolver | `checks.py` | 全部规则 |

### 3.2 模型配置

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| model | qwen3.7-flash | 构建与审核默认模型 |
| route | image | B001 默认走原图路径 |
| fact_extraction_retries | 1 | 取证格式错误时重试一次 |

**代码位置**: `audit_policy.py:56`（`model_and_tool_config`）

### 3.3 进阶规则配置

- 每条进阶规则在所属规则族的 `RULES` 中登记
- `advanced_structured_rules` 可指定启用子集，如 `["R014@3.0", "R041@3.0"]`
- 空列表使进阶规则走直接审核
- 视觉关系方案通过 `advanced_visual_relation_rules` 启用

---

## 4. 评估门槛

### 4.1 质量指标

| 指标 | 公式 | 门槛 |
|------|------|------|
| A（全准确率） | 正确单元数 / all | 无硬门槛，按赛题评分 |
| U（pass/reject 准确率） | 正确 pass/reject 数 / 真值 pass/reject 数 | 全 ambiguous 真值组使用 U=A |
| Q（综合质量） | 0.7A + 0.3U | 基础 20 分 = 16×两版本 Q 均值 + 4×基础对照 |

### 4.2 对照验证

- 对照组全部成员合法且标签、适用性均正确才算正确
- 仅输出一致不计为正确
- 对照包括决定性事实变化、无关版式或顺序变化、B001 版本变化

### 4.3 插件评估

- `quality` 插件：复用官方联合正确率与 Q
- `evidence` 插件：核对证据格式、材料页、参考原文、标注框
- 插件独立进程运行，超时/崩溃不影响主流程

---

## 5. 版本管理

### 5.1 产物版本

- 每次 `build` 生成唯一 `artifact_version`
- 产物目录包含 `sop.json` 和 `build_policy.json`
- 版本与规则实现、运行依赖、原文哈希绑定

**代码位置**: `audit_policy.py:114`（`artifact_version` 字段）

### 5.2 版本共存

- B001 3.0 和 3.1 同时可选
- 产物分别保存在 `b001/3.0/` 和 `b001/3.1/`
- 旧产物不被覆盖，可回查历史版本

### 5.3 缓存隔离

- 缓存键含版本与材料 hash
- 无旧结论冒用
- 规则解读缓存在 `.rule-memory/`，与输出绑定

### 5.4 版本选择

- 任务显式指定版本
- 不按系统时间或"最新版本"自动选择
- 运行轨迹解析到指定版本的阈值配置

---

## 6. 回滚策略

### 6.1 回滚触发条件

- 出现新增联合错误
- 出现执行错误
- 保护集新增错误 > 0
- 反馈准确率下降

**代码位置**: `packaging_certificate.py:63`（`rollback_conditions`）

### 6.2 回滚执行

- 切回上一个构建产物
- 活动指针与运行依赖恢复到原版本 hash
- 已冻结的结构化规则产物如果提示运行代码依赖不同，使用当前代码重新构建

### 6.3 迭代保护

- baseline 不可事后重写
- candidate 有父版本
- 保护集新增错误为 0、反馈准确率不下降且无新增执行错误时才具备激活资格
- 未满足门槛保留 baseline

---

## 7. 构建质量门禁

### 7.1 构建要求

- 产生可加载产物且无手工补文件
- 真实输出记录与新产物版本绑定
- 无重复活动版本
- 非确定性内容变化有记录
- 记录 error 和失败步骤，不伪装 built

**代码位置**: `audit_policy.py:77-115`（`from_record` 校验逻辑）

### 7.2 幂等性

- 重复建设幂等
- 重试可恢复
- 错误可定位

### 7.3 依赖解析

- 依赖全部存在且能解析到模型/工具配置
- 均指向相同规则正文 SHA

---

## 8. 变更影响分析

### 8.1 版本差异识别

- B001 3.0 → 3.1 唯一变化：小包装阈值 100mm → 80mm
- 不捏造其他规则变化
- 至少一项不受影响能力被复用

### 8.2 选择性重建

- 影响列表等于真实依赖图的传递依赖集合
- 至少一条受影响规则重建，一条无关规则复用原 hash
- 覆盖全部受影响规则，未漏掉间接依赖

### 8.3 干净环境抽样

- 10 条可重建
- 不需组织方手动修源码

---

## 9. 成本与用量

### 9.1 自报成本

- `cost_units` 允许为 null 表示未知
- 仅作自报诊断，不用于费用计分
- 正式费用与用量由组织方记录

### 9.2 用量记录

- 逐次 API 明细包含 token、缓存和接口延迟
- 分组汇总和逐次明细分别保存
- 缺少网关用量的字段为 null

---

## 10. 实现对照

本文档与 [`audit_agent/business_rules/audit_policy.py`](../../audit_agent/business_rules/audit_policy.py) 记录当前可执行的产物校验与路由逻辑。

主要校验入口：
- 产物加载：`AuditPolicy.from_record(value)`
- 路线生成：`_structured_route(key, text, value, packaging, advanced)`
- 原文校验：`_check_source(key, artifact, spec)`
