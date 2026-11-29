"""内部审核结果和可引用的材料证据。序列化格式由官方协议适配层决定。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class EvidenceReference:
    material_id: str
    page_index: int
    fact: str
    bbox: tuple | None = None
    rule_quote: str | None = None


@dataclass(frozen=True)
class Decision:
    execution_status: str
    label: str | None
    applicability: str | None
    reason_code: str
    reason: str
    evidence: tuple[EvidenceReference, ...] = ()
    checks: tuple[dict, ...] = ()
    error_code: str | None = None

    @classmethod
    def completed(cls, label, applicability, reason_code, reason, evidence=(), *, checks=()):
        return cls("completed", label, applicability, reason_code, reason,
                   tuple(EvidenceReference(**row) for row in evidence), tuple(checks))

    @classmethod
    def failed(cls, error_code):
        return cls("error", None, None, "execution_error", error_code, error_code=error_code)
