"""LangGraph node functions. Each does ONE major job and returns only the state keys it changes."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from langgraph.types import interrupt

import config
from agents.bug_analyst import analyze_bugs
from agents.fix_reviewer import propose_fix, verify_fix
from agents.llm import LLMClient, LLMUnavailable
from agents.test_generator import generate_test
from database.history import save_analysis
from rag.retriever import Retriever
from rag.vector_store import CodeVectorStore
from tools.patch_manager import PatchError, apply_patch, apply_snippet
from tools.repo_scanner import ScanError, scan_repository
from tools.report_generator import build_markdown
from tools.static_analysis import analyze_static
from tools.test_runner import bug_test_status, passing_ids, run_pytest, generated_test_filename


@dataclass
class Deps:
    """Objects that cannot live in the (serialisable) graph state."""
    llm: LLMClient | None = None
    use_rag: bool = True
    embedder: object | None = None
    persist_dir: Path | None = None
    db_path: Path | None = None
    reports_dir: Path | None = None
    retriever: Retriever | None = None
    store: CodeVectorStore | None = None


def _calls(deps: Deps) -> int:
    return deps.llm.calls if deps.llm else 0


def _rag_log(deps: Deps) -> list[dict]:
    """Retrievals are recorded by the Retriever object; copy them into the state for the UI and report."""
    return list(deps.retriever.log) if deps.retriever else []


# 1 ---------------------------------------------------------------------------------------------
def scan_repo(state: dict, deps: Deps) -> dict:
    try:
        scan = scan_repository(state["project_path"])
    except ScanError as exc:
        return {"fatal_error": str(exc), "errors": [str(exc)], "bugs": [], "fixes": {}, "tests": {}}
    return {"project_path": str(scan.root), "project_name": scan.name, "files": scan.files,
            "structure": scan.structure, "file_count": scan.file_count, "scan_warnings": scan.warnings,
            "errors": [], "bugs": [], "tests": {}, "fixes": {}, "fix_queue": [], "fix_attempts": {},
            "retrieval_log": [], "api_calls": 0}


# 2 ---------------------------------------------------------------------------------------------
def static_analysis(state: dict, deps: Deps) -> dict:
    findings, warnings = analyze_static(Path(state["project_path"]), state["files"])
    return {"static_findings": findings, "errors": state["errors"] + warnings}


# 3 ---------------------------------------------------------------------------------------------
def index_code(state: dict, deps: Deps) -> dict:
    if not deps.use_rag:
        return {"rag_info": {"status": "disabled", "chunks": 0, "embedder": "n/a", "files": []}}
    try:
        deps.store = CodeVectorStore(state["project_path"], deps.persist_dir, deps.embedder)
        info = deps.store.index(state["files"])
        stats = deps.store.stats()
        deps.retriever = Retriever(deps.store)
        return {"rag_info": {**info, "files": stats["files"]}}
    except Exception as exc:                          # RAG is optional: continue without it
        deps.retriever = None
        return {"rag_info": {"status": "failed", "chunks": 0, "embedder": "n/a", "files": []},
                "errors": state["errors"] + [f"RAG indexing failed, continuing without RAG: {exc}"]}


# 4 ---------------------------------------------------------------------------------------------
def bug_analyst(state: dict, deps: Deps) -> dict:
    try:
        bugs = analyze_bugs(state["files"], state["static_findings"], deps.llm, deps.retriever)
    except LLMUnavailable as exc:
        return {"fatal_error": str(exc), "errors": state["errors"] + [str(exc)], "api_calls": _calls(deps)}
    return {"bugs": bugs, "api_calls": _calls(deps), "retrieval_log": _rag_log(deps)}


# 5 ---------------------------------------------------------------------------------------------
def test_generator(state: dict, deps: Deps) -> dict:
    tests, errors = {}, list(state["errors"])
    for bug in state["bugs"][: config.MAX_BUGS_TO_TEST]:
        try:
            code, problem = generate_test(bug, state["files"], deps.llm, deps.retriever)
        except LLMUnavailable as exc:
            errors.append(str(exc))
            break
        if code is None:
            errors.append(f"{bug['id']}: no usable test ({problem})")
        else:
            tests[bug["id"]] = {"file": generated_test_filename(bug["id"]), "code": code}
    return {"tests": tests, "errors": errors, "api_calls": _calls(deps), "retrieval_log": _rag_log(deps)}


# 6 ---------------------------------------------------------------------------------------------
def run_tests(state: dict, deps: Deps) -> dict:
    run = run_pytest(Path(state["project_path"]), {t["file"]: t["code"] for t in state["tests"].values()})
    bugs = [dict(b) for b in state["bugs"]]
    queue = []
    for bug in bugs:
        if bug["id"] not in state["tests"]:
            bug["repro"] = "no_tests"
            bug["status"] = "Unverified (no test generated)"
            continue
        bug["repro"] = bug_test_status(run, bug["id"])
        if bug["repro"] == "reproduced":
            bug["status"] = "Reproduced by test"
            queue.append(bug["id"])
        elif bug["repro"] == "not_reproduced":
            bug["status"] = "Unverified (test passed - possible false positive)"
        else:
            bug["status"] = "Unverified (test could not run correctly)"
    errors = state["errors"] + (["Test run timed out."] if run["timed_out"] else [])
    return {"test_run": run, "bugs": bugs, "fix_queue": queue, "errors": errors}


# 7 ---------------------------------------------------------------------------------------------
def fix_reviewer(state: dict, deps: Deps) -> dict:
    """One fix attempt for the first bug in the queue. The router loops back while the queue is non-empty."""
    queue = list(state["fix_queue"])
    bug_id = queue[0]
    bug = next(b for b in state["bugs"] if b["id"] == bug_id)
    attempts = dict(state["fix_attempts"])
    attempts[bug_id] = attempts.get(bug_id, 0) + 1
    fixes = dict(state["fixes"])
    previous = fixes.get(bug_id)
    try:
        fix = propose_fix(bug, state["test_run"], state["files"], deps.llm, deps.retriever,
                          previous if previous and previous["status"] == "failed_verification" else None)
        fix = verify_fix(fix, Path(state["project_path"]), state["files"],
                         {t["file"]: t["code"] for t in state["tests"].values()}, state["test_run"])
    except LLMUnavailable as exc:
        return {"fix_queue": [], "errors": state["errors"] + [str(exc)], "api_calls": _calls(deps)}
    fix["attempt"] = attempts[bug_id]
    fix["status"] = "proposed" if fix["verified"] else "failed_verification"
    fixes[bug_id] = fix
    if fix["verified"] or attempts[bug_id] >= config.MAX_FIX_ATTEMPTS:
        queue.pop(0)                                  # done with this bug
    return {"fixes": fixes, "fix_attempts": attempts, "fix_queue": queue, "api_calls": _calls(deps),
            "retrieval_log": _rag_log(deps)}


# 8 ---------------------------------------------------------------------------------------------
def human_approval(state: dict, deps: Deps) -> dict:
    """Pause the graph until the user decides about the next proposed fix (approve / reject / stop)."""
    pending = [bid for bid, f in state["fixes"].items() if f["status"] == "proposed"]
    if not pending:
        return {"decision": "done"}
    bug_id = pending[0]
    decision = interrupt({"bug_id": bug_id, "fix": state["fixes"][bug_id]})      # <- workflow stops here
    fixes = {k: dict(v) for k, v in state["fixes"].items()}
    if decision == "approve":
        fixes[bug_id]["status"] = "approved"
    elif decision == "reject":
        fixes[bug_id]["status"] = "rejected"
    else:                                              # "stop": reject everything still pending
        decision = "stop"
        for f in fixes.values():
            if f["status"] == "proposed":
                f["status"] = "rejected"
    return {"fixes": fixes, "decision": decision, "current_fix_id": bug_id}


# 9 ---------------------------------------------------------------------------------------------
def apply_fix(state: dict, deps: Deps) -> dict:
    """Apply ONE user-approved fix to the real project (original is backed up first)."""
    fixes = {k: dict(v) for k, v in state["fixes"].items()}
    files = dict(state["files"])
    fix = fixes[state["current_fix_id"]]
    errors = list(state["errors"])
    try:
        new_source = apply_snippet(files[fix["file"]], fix["original_code"], fix["fixed_code"])
        backup = apply_patch(Path(state["project_path"]), fix["file"], new_source)
        files[fix["file"]] = new_source
        fix["status"], fix["backup"] = "applied", str(backup)
    except PatchError as exc:
        fix["status"] = "apply_failed"
        errors.append(f"{fix['bug_id']}: could not apply the fix ({exc})")
    return {"fixes": fixes, "files": files, "errors": errors}


# 10 --------------------------------------------------------------------------------------------
def regression_tests(state: dict, deps: Deps) -> dict:
    """Re-run every test on a copy of the now-patched project and compare with the previous run."""
    before = passing_ids(state["test_run"])
    run = run_pytest(Path(state["project_path"]), {t["file"]: t["code"] for t in state["tests"].values()})
    fixes = {k: dict(v) for k, v in state["fixes"].items()}
    bugs = [dict(b) for b in state["bugs"]]
    fix = fixes[state["current_fix_id"]]
    fix["post_apply_regressions"] = sorted(before - passing_ids(run))
    if fix["status"] == "applied" and bug_test_status(run, fix["bug_id"]) == "not_reproduced":
        for b in bugs:
            if b["id"] == fix["bug_id"]:
                b["status"] = "Fixed (tests pass after approved fix)"
    return {"regression_run": run, "test_run": run, "fixes": fixes, "bugs": bugs}


# 11 --------------------------------------------------------------------------------------------
def final_report(state: dict, deps: Deps) -> dict:
    state = {**state, "api_calls": _calls(deps) or state.get("api_calls", 0)}
    markdown = build_markdown(state)
    reports_dir = Path(deps.reports_dir or config.REPORTS_DIR)
    reports_dir.mkdir(parents=True, exist_ok=True)
    name = "".join(c if c.isalnum() or c in "-_" else "_" for c in state.get("project_name", "project"))
    path = reports_dir / f"RepoPilot_{name}_{time.strftime('%Y%m%d-%H%M%S')}.md"
    path.write_text(markdown, encoding="utf-8")
    analysis_id = save_analysis(state, markdown, deps.db_path)
    return {"report_markdown": markdown, "report_path": str(path), "analysis_id": analysis_id,
            "api_calls": state["api_calls"]}
