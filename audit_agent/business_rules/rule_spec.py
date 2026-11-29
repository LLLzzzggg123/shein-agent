"""冻结结构化规则的版本、适用条件、取证要求与判定方式。"""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class RuleSpec:
    rule_id: str
    rule_version: str
    execution_mode: str
    source_sha256: str
    applicability: dict
    evidence_requirements: tuple[str, ...]
    checks: tuple[str, ...]
    decision_policy: tuple[str, ...]

    def to_record(self):
        record = asdict(self)
        for field in ("evidence_requirements", "checks", "decision_policy"):
            record[field] = list(record[field])
        return record
