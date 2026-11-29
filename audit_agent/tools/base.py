"""工具统一返回 ToolResult。兼容调用可通过 unwrap 取数据或转出原异常。"""

from dataclasses import dataclass
from collections.abc import Callable
from typing import Generic, Protocol, TypeVar


T = TypeVar("T")
T_co = TypeVar("T_co", covariant=True)


@dataclass(frozen=True)
class ToolResult(Generic[T]):
    data: T | None = None
    error: Exception | None = None

    def unwrap(self):
        if self.error is not None:
            raise self.error
        return self.data


class Tool(Protocol[T_co]):
    def run(self, *args, **kwargs) -> ToolResult[T_co]:
        ...


@dataclass(frozen=True)
class FunctionTool:
    """将已有 Python 函数适配为工具。"""

    handler: Callable[..., object]

    def run(self, *args, **kwargs):
        try:
            return ToolResult(data=self.handler(*args, **kwargs))
        except Exception as error:
            return ToolResult(error=error)
