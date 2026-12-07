# 产品服务

`rules.py` 保存规则导入快照与坏行，`runs.py` 处理原有单条构建和审核，`batches.py` 冻结批次成员并执行领取，`review.py` 读取材料与导出快照，`versions.py` 负责产物核验、标准比较与指针切换，`evaluations.py` 提供评估插件配置及独立报告，`persistence.py` 提供重启检查点。服务通过 `storage.ProductStore` 访问 SQLite。
