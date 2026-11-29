"""把有统一 ToolResult 的工具与工作流中的工具名绑定。"""

from ..core.registry import Registry
from .base import FunctionTool, Tool, ToolResult


class ToolRegistry:
    def __init__(self, handlers=None):
        self._tools: Registry[Tool] = Registry(
            {name: self._adapt(handler) for name, handler in (handlers or {}).items()}
        )

    @staticmethod
    def _adapt(handler):
        if callable(handler):
            return FunctionTool(handler)
        if callable(getattr(handler, "run", None)):
            return handler
        raise ValueError("工具需要可调用函数或实现 run 接口")

    @classmethod
    def from_client(cls, client):
        """使用已有客户端的实现，兼容只提供部分能力的离线客户端。"""
        methods = {"chat": "chat", "ocr": "read_image", "analyze_rule": "analyze_rule"}
        handlers = {}
        for name, method in methods.items():
            handler = getattr(client, method, None)
            if callable(handler):
                handlers[name] = handler
        return cls(handlers)

    def __contains__(self, name):
        return name in self._tools

    def with_tool(self, name, handler):
        """返回带有新增或替换工具的注册表。"""
        configured = ToolRegistry()
        configured._tools = self._tools.with_entry(name, self._adapt(handler))
        return configured

    def run(self, name, /, *args, **kwargs):
        """执行工具，返回可显式检查的结果。"""
        if name not in self._tools:
            return ToolResult(error=ValueError(f"未注册工具 {name}"))
        try:
            result = self._tools[name].run(*args, **kwargs)
            if not isinstance(result, ToolResult):
                raise TypeError(f"工具 {name} 须返回 ToolResult")
            return result
        except Exception as error:
            return ToolResult(error=error)

    def call(self, name, /, *args, **kwargs):
        """兼容早期的直接结果调用方式。"""
        return self.run(name, *args, **kwargs).unwrap()
