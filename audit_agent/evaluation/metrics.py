"""复用官方本地自评公式，并为质量插件整理可汇报的指标。"""


def quality_metrics(inputs, outputs, references):
    from quality import metric

    record = metric(references, outputs, inputs)
    names = ("all", "correct", "accuracy", "applicability_accuracy", "label_only_accuracy",
             "machine_review_rate", "machine_accuracy", "correct_decisive_coverage",
             "quality", "error", "invalid", "missing")
    diagnostics = [{"audit_unit_id": unit, "outcome": outcome, "issues": record["issues"].get(unit, [])}
                   for unit, outcome in record["outcomes"].items()]
    return {name: record[name] for name in names}, diagnostics
