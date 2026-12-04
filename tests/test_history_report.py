from database.history import get_analysis, list_analyses, save_analysis, update_fix_status
from tools.report_generator import build_markdown, markdown_to_pdf

STATE = {
    "project_name": "demo", "file_count": 2, "structure": "a.py", "api_calls": 3,
    "static_findings": [{"tool": "ruff", "file": "a.py", "line": 1, "code": "F401", "message": "unused", "severity": "Low"}],
    "bugs": [{"id": "BUG-001", "file": "a.py", "line": 3, "severity": "High", "confidence": 0.9, "status": "Reproduced by test",
              "repro": "reproduced", "description": "off by one | pipe", "evidence": "e", "suggested_solution": "s"}],
    "tests": {"BUG-001": {"file": "test_repopilot_bug_001.py", "code": "def test_a():\n    assert 1\n"}},
    "test_run": {"passed": 1, "failed": 1, "errors": 0, "tests": [{"file": "x.py", "name": "t", "status": "failed"}]},
    "fixes": {"BUG-001": {"bug_id": "BUG-001", "file": "a.py", "status": "applied", "explanation": "fixed", "diff": "-a\n+b",
                          "bug_tests_passed": True, "regressions": [], "backup": "/tmp/b", "risks": "none"}},
    "rag_info": {"status": "indexed", "chunks": 4, "embedder": "x"}, "retrieval_log": [], "errors": [],
}


def test_history_roundtrip(tmp_path):
    db = tmp_path / "h.sqlite3"
    assert list_analyses(db) == []
    aid = save_analysis(STATE, build_markdown(STATE), db)
    rows = list_analyses(db)
    assert rows[0]["project_name"] == "demo" and rows[0]["bug_count"] == 1 and rows[0]["fixes_applied"] == 1
    got = get_analysis(aid, db)
    assert got["bugs"][0]["id"] == "BUG-001" and got["fixes"][0]["status"] == "applied"
    update_fix_status(aid, "BUG-001", "rejected", db)
    assert get_analysis(aid, db)["fixes"][0]["status"] == "rejected"
    assert get_analysis(999, db) is None


def test_report_markdown_and_pdf(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "SECRET-VALUE")
    md = build_markdown(STATE)
    for heading in ("Repository overview", "Bugs detected", "Static analysis", "RAG retrieval", "Generated tests",
                    "Test results", "Proposed fixes", "Applied fixes", "Remaining issues"):
        assert heading in md
    assert "SECRET-VALUE" not in md
    pdf = markdown_to_pdf(md)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
