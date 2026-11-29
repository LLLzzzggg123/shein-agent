"""结论质量插件，委托官方公开工具计算联合正确率和 Q。"""

from ..evaluation.metrics import quality_metrics
from .base import PluginSpec


def evaluate(inputs, outputs, references, context):
    metrics, diagnostics = quality_metrics(inputs, outputs, references)
    spec = PluginSpec(context["plugin_id"], "audit_agent.plugins.quality:evaluate", context["plugin_version"])
    return spec.report(metrics, diagnostics)
