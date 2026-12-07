# 公开开发集演示回放

这些文件采自视觉关系对照实验，用于工作台离线演示。

- `official/current/predictions.jsonl` 保存公开开发集 64 条历史预测。
- `official/current/usage.jsonl` 仅保留回放所需的审核单元 ID 和每次调用的总 Token 数。
- `official/visual/predictions.jsonl` 保存视觉关系方案在其中 12 个审核单元的历史预测。
- `current/artifact/` 保存基线预测对应的冻结构建产物，用于核对原始版本标识和哈希。用当前代码推理时应重新构建产物。

组织方的材料、参考证据和评分依据从本地官方资料包读取。演示回放的 Token 数属于历史调用，回放本身无需 API。
