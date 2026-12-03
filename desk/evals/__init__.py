"""Stage 6 (Ch13): OpenTelemetry GenAI tracing, 3-type graders, and isolated sandbox eval runner."""

from importlib import import_module

_EXPORTS = {
    "GenAITracer": "tracing", "OTelSpan": "tracing",
    "build_default_eval_datasets": "runner", "run_eval_suite": "runner",
    "calibrate_judge": "graders", "grade_code_based": "graders",
    "grade_trajectory": "graders", "grade_trial": "graders", "llm_judge_score": "graders",
}


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    return getattr(import_module("desk.evals." + _EXPORTS[name]), name)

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
