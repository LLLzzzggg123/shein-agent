"""商品审核 Agent 的 Python 导入入口。

通过 from audit_agent import AuditPipeline, ToolRegistry 可以拿到审核和工具注册接口。
实验脚本及调用方可使用这里公开的入口，减少对包内目录路径的依赖。
命令行参数和默认工具装配由 cli.py 处理。
"""

from .tools import ToolRegistry
from .workflows.audit_pipeline import AuditPipeline

__all__ = ["AuditPipeline", "ToolRegistry"]
