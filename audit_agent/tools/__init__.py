"""向审核流程公开工具注册表。

ToolRegistry 按工具名提供具体实现。默认千问实现位于 qwen_client.py。
命令行从 cli.make_tools 装配默认工具，实验也可以直接传入自定义注册表。
"""

from .base import Tool, ToolResult
from .registry import ToolRegistry

__all__ = ["Tool", "ToolRegistry", "ToolResult"]
