"""Stage 5 (Ch12): Multi-agent orchestrator, specialized workers, verifier, blackboard & A2A."""

from desk.agents.a2a import PricingAuditorA2AService
from desk.agents.blackboard import Blackboard
from desk.agents.orchestrator import LeadOrchestrator
from desk.agents.verifier import VerifierAgent
from desk.agents.workers import PolicyAuditor, PricingAuditor, Summariser

__all__ = [
    "Blackboard",
    "LeadOrchestrator",
    "PolicyAuditor",
    "PricingAuditor",
    "PricingAuditorA2AService",
    "Summariser",
    "VerifierAgent",
]
