"""SQLite history of analyses. Kept deliberately simple (plain sqlite3, JSON columns)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY AUTOINCREMENT, project_name TEXT NOT NULL, project_path TEXT,
    analysis_date TEXT NOT NULL, total_files INTEGER, bug_count INTEGER, tests_generated INTEGER,
    tests_passed INTEGER, tests_failed INTEGER, fixes_applied INTEGER, summary TEXT, report_markdown TEXT);
CREATE TABLE IF NOT EXISTS bugs (
    analysis_id INTEGER, bug_id TEXT, file_path TEXT, line INTEGER, severity TEXT, status TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS test_results (
    analysis_id INTEGER, bug_id TEXT, test_file TEXT, test_name TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS fixes (
    analysis_id INTEGER, bug_id TEXT, file_path TEXT, status TEXT, data TEXT);
"""


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def summarize(state: dict) -> dict:
    """Numbers shown on the dashboard and stored with each analysis."""
    run = state.get("regression_run") or state.get("test_run") or {}
    fixes = state.get("fixes", {})
    return {
        "total_files": state.get("file_count", 0),
        "bug_count": len(state.get("bugs", [])),
        "tests_generated": len(state.get("tests", {})),
        "tests_passed": run.get("passed", 0),
        "tests_failed": run.get("failed", 0) + run.get("errors", 0),
        "fixes_applied": sum(1 for f in fixes.values() if f.get("status") == "applied"),
    }


def save_analysis(state: dict, report_markdown: str, db_path: Path | None = None) -> int:
    s = summarize(state)
    summary = f"{s['bug_count']} potential bugs, {s['fixes_applied']} fixes applied"
    with _connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO analyses (project_name, project_path, analysis_date, total_files, bug_count, "
            "tests_generated, tests_passed, tests_failed, fixes_applied, summary, report_markdown) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (state.get("project_name", "?"), str(state.get("project_path", "")),
             datetime.now().strftime("%Y-%m-%d %H:%M:%S"), s["total_files"], s["bug_count"],
             s["tests_generated"], s["tests_passed"], s["tests_failed"], s["fixes_applied"], summary,
             report_markdown))
        aid = cur.lastrowid
        for b in state.get("bugs", []):
            conn.execute("INSERT INTO bugs VALUES (?,?,?,?,?,?,?)",
                         (aid, b["id"], b["file"], b["line"], b["severity"], b["status"], json.dumps(b)))
        for t in (state.get("test_run") or {}).get("tests", []):
            conn.execute("INSERT INTO test_results VALUES (?,?,?,?,?)",
                         (aid, None, t["file"], t["name"], t["status"]))
        for bid, f in state.get("fixes", {}).items():
            slim = {k: v for k, v in f.items() if k not in ("test_run", "new_source")}
            conn.execute("INSERT INTO fixes VALUES (?,?,?,?,?)",
                         (aid, bid, f.get("file"), f.get("status"), json.dumps(slim)))
    return int(aid)


def list_analyses(db_path: Path | None = None, limit: int = 50) -> list[dict]:
    with _connect(db_path) as conn:
        rows = conn.execute("SELECT id, project_name, analysis_date, total_files, bug_count, tests_generated, "
                            "tests_passed, tests_failed, fixes_applied, summary FROM analyses "
                            "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_analysis(analysis_id: int, db_path: Path | None = None) -> dict | None:
    with _connect(db_path) as conn:
        row = conn.execute("SELECT * FROM analyses WHERE id=?", (analysis_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["bugs"] = [json.loads(r["data"]) for r in
                          conn.execute("SELECT data FROM bugs WHERE analysis_id=?", (analysis_id,))]
        result["fixes"] = [{**json.loads(r["data"]), "status": r["status"]} for r in
                           conn.execute("SELECT status, data FROM fixes WHERE analysis_id=?", (analysis_id,))]
        result["test_results"] = [dict(r) for r in
                                  conn.execute("SELECT * FROM test_results WHERE analysis_id=?", (analysis_id,))]
    return result


def update_fix_status(analysis_id: int, bug_id: str, status: str, db_path: Path | None = None) -> None:
    with _connect(db_path) as conn:
        conn.execute("UPDATE fixes SET status=? WHERE analysis_id=? AND bug_id=?", (status, analysis_id, bug_id))
