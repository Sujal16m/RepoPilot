"""Static analysis: simple AST checks plus Ruff. These are *warnings*, not confirmed bugs."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

# Ruff rules worth showing: pyflakes (F), syntax errors (E9) and a few bugbear rules (B).
RUFF_RULES = "F,E9,B"
HIGH_RULES = ("F821", "F822", "F823", "E9", "B002", "B018", "F811")   # undefined names, syntax errors...
MEDIUM_RULES = ("B006", "B008", "B023", "B015", "F632", "F601", "B007")


def _severity_for_ruff(code: str) -> str:
    if code.startswith(HIGH_RULES):
        return "High"
    if code.startswith(MEDIUM_RULES):
        return "Medium"
    return "Low"


def _finding(tool: str, file: str, line: int, code: str, message: str, severity: str) -> dict:
    return {"tool": tool, "file": file, "line": line, "code": code, "message": message, "severity": severity}


def ast_checks(rel_path: str, source: str) -> list[dict]:
    """A handful of cheap structural checks that often indicate real bugs."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [_finding("ast", rel_path, exc.lineno or 1, "AST000", f"Syntax error: {exc.msg}", "High")]

    findings: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append(_finding("ast", rel_path, node.lineno, "AST001",
                                     "Bare 'except:' hides errors (catches KeyboardInterrupt too).", "Low"))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    findings.append(_finding("ast", rel_path, node.lineno, "AST002",
                                             f"Mutable default argument in '{node.name}' is shared between calls.",
                                             "Medium"))
        if isinstance(node, ast.Compare):
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(right, ast.Constant) and right.value is None:
                    findings.append(_finding("ast", rel_path, node.lineno, "AST003",
                                             "Comparison to None with ==/!=; use 'is'/'is not'.", "Low"))
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(right, ast.Constant) \
                        and isinstance(right.value, (int, str, float)) and not isinstance(right.value, bool):
                    findings.append(_finding("ast", rel_path, node.lineno, "AST004",
                                             "'is' used with a literal; use '==' instead.", "Medium"))
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) \
                and isinstance(node.right, ast.Constant) and node.right.value == 0:
            findings.append(_finding("ast", rel_path, node.lineno, "AST005",
                                     "Division by the constant zero.", "High"))
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Tuple) and node.test.elts:
            findings.append(_finding("ast", rel_path, node.lineno, "AST006",
                                     "Assertion on a non-empty tuple is always true.", "Medium"))
    return findings


def run_ruff(project_root: Path, rel_files: list[str], timeout: int = 60) -> tuple[list[dict], str | None]:
    """Run Ruff on the given files. Returns (findings, warning_message_or_None)."""
    if not rel_files:
        return [], None
    cmd = [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache", "--select", RUFF_RULES,
           "--output-format", "json", *rel_files]
    try:
        proc = subprocess.run(cmd, cwd=project_root, capture_output=True, text=True,
                              timeout=timeout, shell=False)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return [], f"Ruff could not be run: {exc}"
    try:
        items = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return [], f"Ruff produced unreadable output: {proc.stderr[:200]}"
    findings = []
    root = Path(project_root).resolve()
    for item in items:
        try:
            rel = Path(item["filename"]).resolve().relative_to(root).as_posix()
        except (ValueError, KeyError):
            rel = item.get("filename", "?")
        findings.append(_finding("ruff", rel, item.get("location", {}).get("row", 1),
                                 item.get("code") or "RUFF", item.get("message", ""),
                                 _severity_for_ruff(item.get("code") or "")))
    return findings, None


def analyze_static(project_root: Path | None, files: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Run AST checks (always) and Ruff (when a project folder is available)."""
    findings: list[dict] = []
    warnings: list[str] = []
    for rel, source in files.items():
        findings.extend(ast_checks(rel, source))
    if project_root is not None:
        ruff_findings, warn = run_ruff(Path(project_root), list(files))
        findings.extend(ruff_findings)
        if warn:
            warnings.append(warn)
    findings.sort(key=lambda f: (f["file"], f["line"]))
    return findings, warnings
