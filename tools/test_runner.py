"""Run pytest on a temporary COPY of the project (never on the original folder).

Safety notes: temp directory + `shell=False` + timeout + minimal environment + output limit.
This is NOT a full sandbox. Do not analyse untrusted code with it.
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import config

TEST_DIR_NAME = "_repopilot_tests"
FORBIDDEN_IMPORTS = {"subprocess", "socket", "shutil", "requests", "urllib", "http", "ctypes",
                     "multiprocessing", "pty", "smtplib", "ftplib", "webbrowser"}
FORBIDDEN_CALLS = {"eval", "exec", "__import__", "compile", "system", "popen", "remove", "rmtree", "unlink"}
# A failing test caused by one of these exceptions says more about the TEST than about the bug.
BROKEN_TEST_MARKERS = ("ImportError", "ModuleNotFoundError", "NameError", "SyntaxError", "fixture '")


def generated_test_filename(bug_id: str) -> str:
    return "test_repopilot_" + bug_id.lower().replace("-", "_") + ".py"


def validate_test_code(code: str) -> str | None:
    """Best-effort screening of LLM-written tests. Returns a problem description or None if OK."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"generated test is not valid Python ({exc.msg}, line {exc.lineno})"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]]
        else:
            names = []
        bad = [n for n in names if n in FORBIDDEN_IMPORTS]
        if bad:
            return f"generated test imports a forbidden module: {bad[0]}"
        if isinstance(node, ast.Call):
            fn = node.func
            called = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else ""
            if called in FORBIDDEN_CALLS:
                return f"generated test uses a forbidden call: {called}()"
    if not any(isinstance(n, ast.FunctionDef) and n.name.startswith("test") for n in ast.walk(tree)):
        return "generated code contains no test_* function"
    return None


def _minimal_env(workspace: Path) -> dict[str, str]:
    """Environment for the child process. API keys and other secrets are deliberately NOT passed."""
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "LANG", "LC_ALL")
           if k in os.environ}
    paths = [str(workspace)]
    if (workspace / "src").is_dir():
        paths.append(str(workspace / "src"))
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["HOME"] = env["USERPROFILE"] = env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(workspace.parent)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    return env


def _copy_project(src: Path, dst: Path) -> None:
    ignore = shutil.ignore_patterns(*config.IGNORED_DIRS, *config.SENSITIVE_PATTERNS, "*.pyc", "*.egg-info")
    shutil.copytree(src, dst, ignore=ignore, symlinks=False)


def _parse_junit(xml_path: Path) -> list[dict]:
    results: list[dict] = []
    if not xml_path.exists():
        return results
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError:
        return results
    for case in root.iter("testcase"):
        classname, name = case.get("classname", ""), case.get("name", "")
        status, message = "passed", ""
        for tag, mapped in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
            node = case.find(tag)
            if node is not None:
                status = mapped
                message = ((node.get("message") or "") + "\n" + (node.text or "")).strip()[:1500]
                break
        if status == "failed" and any(m in message for m in BROKEN_TEST_MARKERS):
            status = "error"      # the test itself is broken; do not treat it as a reproduced bug
        # classname looks like "_repopilot_tests.test_repopilot_bug_001" (+ ".TestClass")
        file_stem = next((p for p in (classname or name).split(".") if p.startswith("test_")), name)
        results.append({"id": f"{classname}::{name}", "file": file_stem + ".py", "name": name,
                        "status": status, "message": message})
    return results


def run_pytest(project_root: Path, generated_tests: dict[str, str], overrides: dict[str, str] | None = None,
               include_repo_tests: bool = True, timeout: int | None = None) -> dict:
    """Copy the project to a temp dir, write the tests, apply `overrides` (path -> new source) and run pytest."""
    timeout = timeout or config.TEST_TIMEOUT_SECONDS
    tmp = Path(tempfile.mkdtemp(prefix="repopilot_"))
    started = time.time()
    try:
        workspace = tmp / "project"
        _copy_project(Path(project_root), workspace)
        for rel, content in (overrides or {}).items():
            target = (workspace / rel).resolve()
            if workspace.resolve() not in target.parents:
                raise ValueError(f"override path escapes the workspace: {rel}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        test_dir = workspace / TEST_DIR_NAME
        test_dir.mkdir(exist_ok=True)
        for name, code in generated_tests.items():
            (test_dir / Path(name).name).write_text(code, encoding="utf-8")

        junit = tmp / "junit.xml"
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
               f"--junitxml={junit}", "--maxfail=100"]
        if not include_repo_tests:
            cmd.append(TEST_DIR_NAME)
        try:
            proc = subprocess.run(cmd, cwd=workspace, env=_minimal_env(workspace), capture_output=True,
                                  text=True, timeout=timeout, shell=False)
            output, code_, timed_out = (proc.stdout or "") + (proc.stderr or ""), proc.returncode, False
        except subprocess.TimeoutExpired as exc:
            partial = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            output, code_, timed_out = partial + f"\n[timed out after {timeout}s]", -1, True

        tests = _parse_junit(junit)
        count = lambda s: sum(1 for t in tests if t["status"] == s)  # noqa: E731
        return {"tests": tests, "passed": count("passed"), "failed": count("failed"), "errors": count("error"),
                "skipped": count("skipped"), "timed_out": timed_out, "returncode": code_,
                "output": output[-config.MAX_OUTPUT_CHARS:], "duration": round(time.time() - started, 2)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def bug_test_status(run: dict, bug_id: str) -> str:
    """Summarise what the generated tests for one bug say: reproduced / not_reproduced / inconclusive / no_tests."""
    fname = generated_test_filename(bug_id)
    mine = [t for t in run.get("tests", []) if t["file"] == fname]
    if not mine:
        return "inconclusive" if run.get("timed_out") else "no_tests"
    if any(t["status"] == "failed" for t in mine):
        return "reproduced"
    if any(t["status"] == "error" for t in mine):
        return "inconclusive"
    if all(t["status"] == "passed" for t in mine):
        return "not_reproduced"
    return "inconclusive"


def passing_ids(run: dict) -> set[str]:
    return {t["id"] for t in run.get("tests", []) if t["status"] == "passed"}
