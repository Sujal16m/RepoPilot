import pytest

from tools.code_parser import find_enclosing_definition, module_name_for, parse_definitions
from tools.patch_manager import PatchError, apply_patch, apply_snippet, make_diff, restore_backup
from tools.static_analysis import analyze_static, ast_checks
from tools.test_runner import bug_test_status, run_pytest, generated_test_filename, validate_test_code

SRC = "def f(x):\n    return x\n\n\nclass A:\n    def g(self):\n        return 1\n"


def test_ast_extraction():
    defs = {d.name: d for d in parse_definitions(SRC)}
    assert set(defs) == {"f", "A", "A.g"} and defs["A.g"].start_line == 6 and defs["f"].end_line == 2
    assert find_enclosing_definition(SRC, 7).name == "A.g"
    assert parse_definitions("def (:") is None


def test_module_name():
    assert module_name_for("pkg/mod.py") == "pkg.mod" and module_name_for("src/pkg/mod.py", True) == "pkg.mod"


def test_ast_checks_find_issues():
    src = "def f(a=[]):\n    try:\n        return 1/0\n    except:\n        pass\n    if a == None:\n        pass\n"
    codes = {f["code"] for f in ast_checks("m.py", src)}
    assert {"AST001", "AST002", "AST003", "AST005"} <= codes


def test_static_analysis_runs_ruff(tmp_path):
    (tmp_path / "m.py").write_text("import os\n\ndef f():\n    return undefined_name\n")
    findings, warnings = analyze_static(tmp_path, {"m.py": (tmp_path / "m.py").read_text()})
    assert any(f["tool"] == "ruff" and f["code"] == "F821" for f in findings) and not warnings


def test_patch_apply_backup_restore(tmp_path):
    (tmp_path / "m.py").write_text("def f():\n    return 1\n")
    new = apply_snippet((tmp_path / "m.py").read_text(), "    return 1", "    return 2")
    backup = apply_patch(tmp_path, "m.py", new)
    assert "return 2" in (tmp_path / "m.py").read_text() and "return 1" in backup.read_text()
    restore_backup(tmp_path, "m.py", backup)
    assert "return 1" in (tmp_path / "m.py").read_text()
    assert "-    return 1" in make_diff("def f():\n    return 1\n", new, "m.py")


def test_patch_rejects_bad_input(tmp_path):
    (tmp_path / "m.py").write_text("x = 1\nx = 1\n")
    with pytest.raises(PatchError):
        apply_snippet("x = 1\nx = 1\n", "x = 1", "x = 2")          # ambiguous
    with pytest.raises(PatchError):
        apply_snippet("x = 1\n", "y = 9", "y = 1")                 # not found
    with pytest.raises(PatchError):
        apply_patch(tmp_path, "m.py", "def (:")                    # invalid Python
    with pytest.raises(PatchError):
        apply_patch(tmp_path, "../outside.py", "x = 1\n")          # path escape


def test_validate_test_code():
    assert validate_test_code("def test_a():\n    assert True\n") is None
    assert "forbidden" in validate_test_code("import subprocess\ndef test_a():\n    pass\n")
    assert "forbidden" in validate_test_code("def test_a():\n    eval('1')\n")
    assert "no test_" in validate_test_code("x = 1\n")
    assert "not valid" in validate_test_code("def (:")


def test_runner_reproduces_bug_and_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "SECRET-VALUE")
    (tmp_path / "m.py").write_text("def add(a, b):\n    return a - b\n")
    code = ("import os\nfrom m import add\n\ndef test_add():\n    assert add(1, 2) == 3\n\n"
            "def test_env():\n    assert 'GOOGLE_API_KEY' not in os.environ\n")
    run = run_pytest(tmp_path, {generated_test_filename("BUG-001"): code}, include_repo_tests=False)
    assert bug_test_status(run, "BUG-001") == "reproduced"
    assert run["failed"] == 1 and run["passed"] == 1            # key not visible to child process
    assert "SECRET-VALUE" not in run["output"]
    run2 = run_pytest(tmp_path, {generated_test_filename("BUG-001"): code}, overrides={"m.py": "def add(a, b):\n    return a + b\n"})
    assert bug_test_status(run2, "BUG-001") == "not_reproduced"
    assert not (tmp_path / "_repopilot_tests").exists()          # original folder never touched


def test_runner_timeout(tmp_path):
    (tmp_path / "m.py").write_text("x = 1\n")
    run = run_pytest(tmp_path, {"test_repopilot_bug_001.py": "import time\ndef test_a():\n    while True:\n        pass\n"},
                     timeout=3)
    assert run["timed_out"]
