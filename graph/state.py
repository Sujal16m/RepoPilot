"""Shared state passed between LangGraph nodes. Every node returns only the keys it changes."""
from __future__ import annotations

from typing import Any, TypedDict


class RepoPilotState(TypedDict, total=False):
    # input / scan
    project_path: str
    project_name: str
    files: dict[str, str]              # relative path -> source (kept in sync when fixes are applied)
    structure: str
    file_count: int
    scan_warnings: list[str]
    # analysis
    static_findings: list[dict]
    rag_info: dict[str, Any]
    retrieval_log: list[dict]
    bugs: list[dict]                   # Bug Analyst output
    tests: dict[str, dict]             # bug_id -> {"file": ..., "code": ...}
    test_run: dict                     # latest full pytest run (baseline, then after applied fixes)
    # fixing
    fix_queue: list[str]               # bug ids still waiting for a fix attempt
    fix_attempts: dict[str, int]
    fixes: dict[str, dict]             # bug_id -> fix (status: proposed|failed_verification|approved|rejected|applied|apply_failed)
    decision: str                      # last human decision: approve | reject | stop | done
    current_fix_id: str
    regression_run: dict
    # outputs / bookkeeping
    errors: list[str]
    fatal_error: str
    api_calls: int
    report_markdown: str
    report_path: str
    analysis_id: int
