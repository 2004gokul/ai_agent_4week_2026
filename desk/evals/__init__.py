"""Stage 6 (Ch13): OpenTelemetry GenAI tracing, 3-type graders, and isolated sandbox eval runner."""

from desk.evals.graders import calibrate_judge, grade_code_based, grade_trajectory, grade_trial, llm_judge_score
from desk.evals.runner import build_default_eval_datasets, run_eval_suite
from desk.evals.tracing import GenAITracer, OTelSpan

__all__ = [
    "GenAITracer",
    "OTelSpan",
    "build_default_eval_datasets",
    "calibrate_judge",
    "grade_code_based",
    "grade_trajectory",
    "grade_trial",
    "llm_judge_score",
    "run_eval_suite",
]
