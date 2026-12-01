"""Stage 6 (Ch14): Guardrails, XML delimiters, PII redaction, privilege separation & red-team suite."""

from desk.security.classifiers import GuardrailVerdict, classify_input, classify_output
from desk.security.delimiters import wrap_untrusted
from desk.security.pii import contains_raw_pii, redact_pii_obj, redact_pii_text
from desk.security.policy_checks import (
    SecurityViolation,
    compute_mcp_manifest_hash,
    enforce_egress_allowlist,
    enforce_privilege_separation,
    verify_mcp_pinned_hash,
    verify_refund_destination,
)
from desk.security.redteam import build_redteam_dataset, run_redteam_suite

__all__ = [
    "GuardrailVerdict",
    "SecurityViolation",
    "build_redteam_dataset",
    "classify_input",
    "classify_output",
    "compute_mcp_manifest_hash",
    "contains_raw_pii",
    "enforce_egress_allowlist",
    "enforce_privilege_separation",
    "redact_pii_obj",
    "redact_pii_text",
    "run_redteam_suite",
    "verify_mcp_pinned_hash",
    "verify_refund_destination",
    "wrap_untrusted",
]
