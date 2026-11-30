# 迭代 003：F08 证明文件规则结构化

## 摘要

在 `agent-framework` 分支上，把 F08「证明文件结构与时效」剩余的 5 条规则从直接审核迁移为“模型取证、代码判定”：

- R043 证明文件首页材料编号必填
- R044 证明有效期覆盖审核基准日
- R045 覆盖型号逐项明确列出
- R046 作废状态优先
- R047 文件版本与申报一致

完成后，结构化规则版本从 12 个增加到 **17 个**，其余直接审核规则从 50 个减少到 **45 个**。

## 版本与范围

| 项 | 值 |
| --- | --- |
| 日期 | 2026-11-30 |
| 分支 | `agent-framework` |
| 代码提交 | `cdad78c` |
| 构建产物 | `audit-2a677285b27ef011` |
| 规则文件 | `04_最小对接样例/rules.jsonl` |
| 数据范围 | 公开开发集没有 R043–R047 的任务 |
| 验证 | 固定事实单测 + 一条 R043 管线 mock |

## 1. 为什么选 F08

现有 F08 已经实现了 R048「撤回日期边界」，它使用：

- `Fact` / `Field` 保存证书日期和来源
- `parse_date` 处理公历日期
- `Check` 表达 pass / reject / unknown
- `Rule` 绑定原文哈希和判断函数

R043–R047 都是证明文件字段、日期、文案或优先级检查，和 R048 属于同一族，复用成本低，也不需要先扩展框架的适用性接口。

## 2. 五条规则的实现

| 规则 | 取证字段 | 代码判定 |
| --- | --- | --- |
| R043 | `first_page_material_number` | 首页有非空材料编号则 pass；确认缺失 reject；遮挡/不可读 unknown |
| R044 | `start_date`、`end_date` | 两个日期须合法、有序，且 `review_date` 位于闭区间；缺失 reject，读不清 unknown |
| R045 | `covered_models` | 逐项型号须包含 `declared_model`；通配符、系列名、全部型号 reject；列表不完整 unknown |
| R046 | `voided` | 清晰作废标记 reject；确认无标记 pass；模糊标记 unknown |
| R047 | `document_version` | 与 `required_document_version` 完全一致才 pass；缺失 reject，读不清 unknown |

实现位于 [`business_rules/advanced/f08_certificate_validity.py`](../../audit_agent/business_rules/advanced/f08_certificate_validity.py)。

原文哈希由 `04_最小对接样例/rules.jsonl` 的 `rule_text` 计算，构建时会校验：

```text
R043  5d728f8f...e0e88
R044  744993b8...b9767
R045  e70aee7c...77bbc
R046  06ddfc1e...2b8cc
R047  c76aad15...2f949
```

## 3. 边界处理

- **R043**：材料编号字段只读证明文件首页；文件名、二维码和页脚流水号不算
- **R044**：到期日当天仍满足；日期非法、起始日晚于截止日、审核日越界都 reject
- **R045**：不把缺失值当零；不把通配符、系列名或“全部型号”当作逐项覆盖
- **R046**：作废标记优先于有效期；模糊到无法确认时保持 ambiguous
- **R047**：版本比较只做 NFKC 和首尾空白处理，不按新旧自动替代

所有证据都使用整页引用，由 `Fact.references()` 回填真实 `material_id` 和 `page_index`。

## 4. 测试与构建

新增/更新测试：

- `tests/test_advanced_rules.py`
  - R043 有值、确认缺失、遮挡三种状态
  - R044 闭区间、越界、倒序、非法日期、缺一端、不可读
  - R045 包含申报型号、缺型号、通配符、全部型号、缺申报型号
  - R046 作废、无作废、确认缺失、不可读
  - R047 一致、版本不同、缺申报版本、缺文件版本
  - R043 通过真实 `AuditPipeline` 和产物分发，校验证据材料页
- `tests/test_framework_interfaces.py`：规则描述数量从 12 更新为 17
- `tests/test_policy_boundary.py`：进阶规则数量从 10 更新为 15

结果：

```text
65 项离线测试通过
62 个规则版本
17 个结构化版本
45 个直接审核版本
```

测试环境注意：该分支测试默认官方目录位于仓库根目录；当前工作区把资料包放在 `O2_AI商品审核官_资料包/`，运行测试时需要临时链接四个官方目录。`build`/`infer` 可以直接用 `O2_PACK` 指向嵌套资料包。

构建产物：

```text
engine/policy.json
artifact_manifest.json
b001/3.0/...
b001/3.1/...
```

## 5. 影响与限制

- 公开开发集 64 条全部落在原有 12 个结构化版本中，因此这 5 条规则不会改变公开集分数
- R043–R047 没有公开任务，当前只能验证判断函数和管线，不能验证隐藏集上的取证质量
- R045 对“系列名”的判断是关键词级启发式，真实隐藏材料仍可能需要更精确的型号语法
- R046 以“完整检查范围未见作废标记”为 pass；如果任务没有证明文件，是否应判不适用需要后续补充适用性逻辑
- 该批次没有改变 `Rule` / `RuleSpec` / `AuditPolicy` 的接口

## 6. 下一步

按同一模式继续迁移：

1. F08 已完成 6/6
2. 下一批建议 F02/F03/F06/F07 中的纯文本、格式和数值规则
3. 需要适用性分支的规则（如 R017/R018、R055–R059）应先给 `Rule` 增加可选的 applicability 接口
4. 视觉和跨材料规则（F01/F04/F05/F09）最后处理，并补充合成材料测试

分支 `agent-framework` 保持独立，未合并到 `main`。后续 F02/F03/F06/F07 已完成，见[迭代 004](2026-11-30-f02-f07-rules.md)。
