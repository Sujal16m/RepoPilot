"""Agent 3 - Fix and Review: proposes a minimal patch and verifies it in a temporary copy."""
from __future__ import annotations

from pathlib import Path

from agents.llm import LLMClient, extract_tag, render_prompt
from rag.retriever import Retriever, format_context
from tools.code_parser import find_enclosing_definition
from tools.patch_manager import PatchError, apply_snippet, make_diff, validate_python
from tools.test_runner import bug_test_status, passing_ids, run_pytest, generated_test_filename


def propose_fix(bug: dict, test_run: dict, files: dict[str, str], llm: LLMClient,
                retriever: Retriever | None, previous: dict | None = None) -> dict:
    """Ask the model for a minimal patch. Returns a fix dict (without verification results)."""
    source = files[bug["file"]]
    definition = find_enclosing_definition(source, bug["line"])
    func_src = definition.source if definition else "\n".join(source.splitlines()[max(0, bug["line"] - 10):bug["line"] + 10])
    failing = [t for t in test_run.get("tests", []) if t["file"] == generated_test_filename(bug["id"]) and t["status"] == "failed"]
    test_output = "\n\n".join(f"{t['name']}:\n{t['message']}" for t in failing)[:2500] or "(no output)"
    context = "(RAG disabled)"
    if retriever is not None:
        chunks = retriever.retrieve(f"{bug['description']} {' '.join(definition.calls) if definition else ''}",
                                    purpose=f"fix for {bug['id']}: related code",
                                    exclude_spans=[(bug["file"], definition.start_line, definition.end_line)]
                                    if definition else None)
        context = format_context(chunks)
    prev_text = ""
    if previous:
        prev_text = ("Your previous attempt FAILED verification. Previous patch:\n"
                     f"<previous>\n{previous['fixed_code']}\n</previous>\nProblem: {previous.get('failure_reason', '')}\n"
                     "Try a different, still minimal fix.")
    prompt = render_prompt("fix_review", bug_id=bug["id"], file=bug["file"], line=bug["line"],
                           description=bug["description"], evidence=bug["evidence"], test_output=test_output,
                           function_source=func_src, context=context, previous_attempt=prev_text)
    reply = llm.ask(prompt)
    return {"bug_id": bug["id"], "file": bug["file"],
            "original_code": extract_tag(reply, "original").strip("\n"),
            "fixed_code": extract_tag(reply, "fixed").strip("\n"),
            "explanation": extract_tag(reply, "explanation").strip(),
            "risks": extract_tag(reply, "risks").strip()}


def verify_fix(fix: dict, project_root: Path, files: dict[str, str], generated_tests: dict[str, str],
               baseline: dict) -> dict:
    """Apply the patch to a temp copy, rerun every test and compare with the baseline run.

    Fills in: new_source, diff, bug_tests_passed, regressions, test_run, verified, failure_reason.
    """
    fix.update(verified=False, bug_tests_passed=False, regressions=[], test_run=None, diff="", new_source=None)
    if not fix["original_code"].strip() or not fix["fixed_code"].strip():
        fix["failure_reason"] = "The model did not return a usable original/fixed snippet."
        return fix
    try:
        new_source = apply_snippet(files[fix["file"]], fix["original_code"], fix["fixed_code"])
        validate_python(new_source)
    except PatchError as exc:
        fix["failure_reason"] = str(exc)
        return fix
    fix["new_source"] = new_source
    fix["diff"] = make_diff(files[fix["file"]], new_source, fix["file"])
    run = run_pytest(project_root, generated_tests, overrides={fix["file"]: new_source})
    fix["test_run"] = run
    fix["bug_tests_passed"] = bug_test_status(run, fix["bug_id"]) == "not_reproduced"
    before = passing_ids(baseline)
    fix["regressions"] = sorted(before - passing_ids(run))
    fix["verified"] = fix["bug_tests_passed"] and not fix["regressions"]
    if not fix["verified"]:
        fix["failure_reason"] = ("The bug's tests still fail after the patch." if not fix["bug_tests_passed"]
                                 else f"Regressions: {', '.join(fix['regressions'][:5])}")
    return fix
