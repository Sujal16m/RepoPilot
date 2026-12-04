"""Conditional-edge functions. Each returns the NAME of the next node."""
from __future__ import annotations

import config


def _stop(state: dict) -> bool:
    return bool(state.get("fatal_error"))


def after_scan(state: dict) -> str:
    return "final_report" if _stop(state) else "static_analysis"


def after_bug_analyst(state: dict) -> str:
    return "test_generator" if state.get("bugs") and not _stop(state) else "final_report"


def after_test_generation(state: dict) -> str:
    return "run_tests" if state.get("tests") and not _stop(state) else "final_report"


def after_run_tests(state: dict) -> str:
    return "fix_reviewer" if state.get("fix_queue") and not _stop(state) else "final_report"


def after_fix_attempt(state: dict) -> str:
    """Retry while the queue is not empty (the node keeps a bug queued until it is verified or out of attempts)."""
    if _stop(state):
        return "final_report"
    if state.get("fix_queue"):
        return "fix_reviewer"
    return "human_approval" if has_pending(state) else "final_report"


def has_pending(state: dict) -> bool:
    return any(f.get("status") == "proposed" for f in state.get("fixes", {}).values())


def after_approval(state: dict) -> str:
    decision = state.get("decision")
    if decision == "approve":
        return "apply_fix"
    if decision == "reject" and has_pending(state):
        return "human_approval"
    return "final_report"          # stop / done / nothing left


def after_regression(state: dict) -> str:
    return "human_approval" if has_pending(state) else "final_report"


__all__ = ["after_scan", "after_bug_analyst", "after_test_generation", "after_run_tests",
           "after_fix_attempt", "after_approval", "after_regression", "config"]
