# Agent Framework 迁移计划

现状审查完成后，先把可验证的边界抽出来，再接评估。保持同一批模型请求、审核标签、适用性、原因和材料引用可用于回归比较。已有命令参数、规则选择和官方字段继续沿用。

## 文件去向及接口

| 当前文件 | 去向或调整 | 接口影响 |
| --- | --- | --- |
| `audit_agent/__main__.py`、`__init__.py` | 保留入口与公开导出 | `python -m audit_agent` 和现有 Python 导入继续可用 |
| `cli.py` | 保留参数解析、默认依赖装配及显示结果。业务搬到 `workflows/build.py`、`workflows/infer.py` | `build`、`infer` 的参数、路径和输出保持一致 |
| `workflows/audit_pipeline.py` | 保留任务分流，使用 `core/context.py` 和领域 `Decision` | `AuditPipeline.audit(task, inputdir)` 继续返回官方记录 |
| `workflows/structured_audit.py` | 保留适用性、证据规则与轨迹。取证请求和回复解析交给 `agents/evidence_agent.py` | 保留提示、证据格式、重试和判定行为 |
| `workflows/direct_audit.py` | 保留规则计划选择、OCR 编排及回退。模型审核交给 `agents/audit_agent.py` | 保留三种路由与原图回退 |
| `workflows/rule_plan_cache.py` | 保留文件锁与键算法。把解读模型任务放进 `agents/rule_interpreter.py`，计划校验放进 `business_rules/rule_plan.py` | 同内容的旧解读缓存继续可用 |
| `workflows/material_loader.py`、`review_prompts.py` | 读图迁到 `tools/image_loader.py`，提示迁到 `agents/prompts.py` | 当前源码从新路径导入。历史实验使用当时的源码快照 |
| `tools/registry.py`、`tools/__init__.py` | 使用 `core/registry.py` 绑定 `tools/base.py` 的统一工具与结果 | 原 `with_tool`、`call` 继续兼容，新增 `run` 返回 `ToolResult` |
| `tools/qwen_client.py` | 保留 HTTP 适配和事件。规则解读的提示、重试和结果验证委托给 Agent | 保留现有客户端函数与请求格式 |
| `business_rules/packaging_certificate.py`、`advanced_rule_checks.py` | 保留判定算法。用 `RuleSpec` 描述版本、适用条件、取证要求与判定顺序 | 注册及版本描述可扩展。旧规则的条款语义不调整 |
| `business_rules/evidence_schema.py`、`checks.py`、`comparisons.py` | 复用证据、来源、状态和确定性能力。新增统一内部 `Decision` | 证据原值保留，归一化由所属规则负责；官方状态和证据字段沿用 |
| `io/rule_artifacts.py` | 继续冻结策略和代码依赖，新增路径覆盖与规则接口描述 | 新代码需生成新产物，历史产物使用对应源码重放 |
| `io/official_protocol.py` | 协议适配迁到 `contracts/official_protocol.py` | 当前源码从新路径导入。历史实验按各自源码结构加载 |
| `io/usage_report.py` | 保留，供两条批量工作流复用 | token、延迟、错误记录保持原有结构 |
| `experiments/*.py`、`tests/*.py` | 保留运行入口并扩展接口和隔离测试 | 保留历史源码快照选项，现有试验可复查 |

## 新增能力

- `core` 提供跨层共享的运行上下文、追踪状态和通用注册原语。各类专用接口放在各自领域。
- `Decision` 用于内部统一表达业务结论和执行错误。转换由协议适配器完成，条款和轨迹写独立日志。证据沿用 `Fact/Source`，维持原值和来源语义，等标注流程需要稳定证据 ID 或区域地址时再引入。模型未返回可靠的置信度。
- 自研 `evaluate` 加入质量与证据插件、独立进程、超时、只读对象检测及结构化失败报告。质量复用官方公开公式。证据插件核对协议、来源和给定的参考事实，仅报告可核对的内容支持范围。
- `annotate`、`iterate`、Web/API 属于后续功能。本文定义它们如何复用工作流入口和证据边界；当前交付范围是现有命令与本地评估接入。

## 实施顺序和风险

1. 保存整理前的源码，运行已有的离线测试。固定复用已保存的模型响应。
2. 提取运行上下文、工具接口和批量工作流，接入三个有模型任务的 Agent。
3. 统一规则描述和内部结论，回归检查适用性、错误类型、证据引用、分流和原始请求。
4. 接入单独评估进程与插件注册，用公开参考验证质量和证据，再补扩展入口说明。
5. 对 64 条公开任务与 18 次自建材料的历史路线重放，校验官方字段和执行轨迹。补新接口、插件隔离和版本测试。

主要风险来自代码依赖哈希变化、错误回退条件漂移、把公开参考错误传入推理、置信或证据状态损失，以及插件进程失败。通过归档原版本、保持兼容导入、输入隔离和比对原始请求来控制这些风险。运行环境的网络和文件权限仍由部署方配置；本地插件执行器负责进程隔离和超时。

## 实施后的入口

- CLI 提供 `build`、`infer`、`evaluate`。批量代码可直接调用对应的工作流类。
- 加规则走进阶规则登记与能力组合，加工具实现 `ToolResult`，加模型任务用 Agent 注册表注入。操作示例见 [开发指南](../../audit_agent/README.md)。
- 证据插件输出来源、其可核对的原文匹配及定位匹配。自由表述和视觉关系仍需独立核验。完整的竞赛证据评估与标注、迭代、前端服从各自后续协议和验收。
