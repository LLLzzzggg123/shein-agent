# 进阶规则合成测试集

这套数据补充了官方公开开发集未提供样例的 50 条进阶规则，包含 200 个审核任务、242 张 PNG 材料图和 100 组对照。每条规则有 4 个任务，分为两组。对照组用于观察关键证据、申报字段或材料版式变化时，审核结论和证据定位是否符合预期。样本与参考答案均为项目合成，可用于开发、回归和人工复核。

## 查看样本与规则

在 GitHub 打开 [合成数据对照.html](./合成数据对照.html)，下载原始文件后用浏览器打开。规则原文、对照任务和图片都已内嵌，打开后可离线按规则族浏览 100 组对照。

## 文件说明

| 路径 | 内容 |
| --- | --- |
| [inputs/audit_inputs.jsonl](./inputs/audit_inputs.jsonl) | 200 条审核输入，包含规则引用、商品申报和材料引用 |
| [inputs/assets/](./inputs/assets/) | 审核输入引用的 242 张 PNG 材料图 |
| [references/audit_gold.jsonl](./references/audit_gold.jsonl) | 合成的参考结论与证据标注 |
| [references/contrast_groups.jsonl](./references/contrast_groups.jsonl) | 对照样本配对与设计说明 |
| [reference_predictions.jsonl](./reference_predictions.jsonl) | 按提交协议组织的参考输出，用于校验数据 |
| [manifest.json](./manifest.json) | 数据来源、覆盖规则、统计和文件 SHA-256 |

运行模型时读取审核输入和对应材料，再按输入的规则引用加载官方规则包。参考答案、对照组标注和 HTML 留作事后评测或人工检查，避免把参考答案带入模型输入。

## 校验

从仓库根目录执行，将 O2_PACK 改为本地官方资料包路径。

```bash
O2_PACK="/path/to/o2-official-materials"
DATASET="."
python3 "$O2_PACK/02_协议与评分/校验工具/validate_submission.py" \
  --inputs "$DATASET/inputs/audit_inputs.jsonl" \
  --predictions "$DATASET/reference_predictions.jsonl" \
  --references "$DATASET/references/audit_gold.jsonl"
```

参考输出的预期结果为 200 条全对、0 条无效或缺失、Q = 1.0000。评测模型时，将预测文件路径换成模型实际生成的 JSONL。
