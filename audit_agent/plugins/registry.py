"""装配质量、证据及项目配置中启用的评估插件。"""

from ..core.registry import Registry
from .base import PluginSpec


DEFAULT_PLUGINS = Registry({
    "quality": PluginSpec("quality", "audit_agent.plugins.quality:evaluate"),
    "evidence": PluginSpec("evidence", "audit_agent.plugins.evidence:evaluate"),
})


def load_plugins(config=None):
    """用本地配置新增插件、修改版本或关闭已有插件。"""
    if config is None:
        return DEFAULT_PLUGINS
    if not isinstance(config, dict) or set(config) != {"plugins"} or not isinstance(config["plugins"], dict):
        raise ValueError("评估配置须包含 plugins 对象")
    registry = DEFAULT_PLUGINS
    for name, item in config["plugins"].items():
        if not isinstance(item, dict) or set(item) - {"entry", "version", "enabled"}:
            raise ValueError(f"非法评估插件配置 {name}")
        base = registry[name] if name in registry else PluginSpec(name, "")
        entry, version, enabled = (item.get(field, getattr(base, field)) for field in ("entry", "version", "enabled"))
        module, separator, function = entry.partition(":") if isinstance(entry, str) else ("", "", "")
        if not separator or not function.isidentifier() or not all(token.isidentifier() for token in module.split(".")):
            raise ValueError(f"插件入口需为 module:function {name}")
        if not isinstance(version, str) or not version.strip() or type(enabled) is not bool:
            raise ValueError(f"非法插件版本或启用状态 {name}")
        registry = registry.with_entry(name, PluginSpec(name, entry, version, enabled))
    return registry
