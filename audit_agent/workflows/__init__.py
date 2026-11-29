"""组织从单条商品任务到审核结果的运行流程。

audit_pipeline 负责分流。structured_audit 和 direct_audit 实现各自的审核方式。
材料读取、审核提示词和规则解读缓存放在这一层，规则判断函数位于 business_rules。
"""
