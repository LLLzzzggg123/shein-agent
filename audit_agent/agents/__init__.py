"""装配默认的审核和取证 Agent。规则解读通过规则工具单独注入。"""

from ..core.registry import Registry
from .audit_agent import AuditAgent
from .evidence_agent import EvidenceAgent


def default_agents():
    return Registry({"audit": AuditAgent(), "evidence": EvidenceAgent()})
