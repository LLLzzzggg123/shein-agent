"""为工具、模型任务和独立插件提供名称注册。各层自己定义调用协议。"""

from typing import Generic, TypeVar


T = TypeVar("T")


class Registry(Generic[T]):
    def __init__(self, entries=None):
        self._entries: dict[str, T] = dict(entries or {})

    def __contains__(self, name):
        return name in self._entries

    def __getitem__(self, name):
        return self._entries[name]

    def with_entry(self, name, value):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("注册名称必须为非空字符串")
        return Registry(self._entries | {name: value})
