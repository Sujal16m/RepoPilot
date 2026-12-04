"""Headless smoke test of the Streamlit UI (uses a workflow state produced with the fake LLM)."""
import os
import shutil
from pathlib import Path

os.environ["REPOPILOT_EMBEDDINGS"] = "hash"

from streamlit.testing.v1 import AppTest

from graph.nodes import Deps
from graph.workflow import build_workflow
from tests.fakes import make_llm
from tools.repo_scanner import scan_repository

SAMPLE = Path(__file__).parent / "sample_projects" / "inventory_app"


def _prepared_app(tmp_path):
    project = tmp_path / "inventory_app"
    shutil.copytree(SAMPLE, project)
    scan = scan_repository(project)
    deps = Deps(llm=make_llm(scan.files), persist_dir=tmp_path / "c", db_path=tmp_path / "h.db", reports_dir=tmp_path / "r")
    graph = build_workflow(deps)
    cfg = {"configurable": {"thread_id": "ui"}}
    graph.invoke({"project_path": str(project)}, cfg)
    at = AppTest.from_file(str(Path(__file__).parent.parent / "app.py"), default_timeout=60)
    at.session_state["project"], at.session_state["graph"], at.session_state["cfg"] = scan, graph, cfg
    snap = graph.get_state(cfg)
    at.session_state["state"], at.session_state["waiting"] = dict(snap.values), True
    at.session_state["pending"] = snap.tasks[0].interrupts[0].value
    return at, project, graph, cfg


def test_every_page_renders(tmp_path):
    at, *_ = _prepared_app(tmp_path)
    at.run()
    assert not at.exception
    for page in ["Dashboard", "Upload Repository", "Bug Analysis", "RAG Explorer", "Test Results", "Fix Review", "Final Report"]:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, f"{page}: {[e.value for e in at.exception]}"


def test_approve_and_reject_buttons(tmp_path):
    at, project, graph, cfg = _prepared_app(tmp_path)
    at.run()
    at.sidebar.radio[0].set_value("Fix Review").run()
    labels = [b.label for b in at.button]
    assert "✅ Approve and Apply Fix" in labels and "❌ Reject Fix" in labels
    before = {p.name: p.read_text() for p in project.glob("*.py")}
    next(b for b in at.button if b.label.startswith("✅")).click().run()
    assert not at.exception
    after = {p.name: p.read_text() for p in project.glob("*.py")}
    assert sum(before[k] != after[k] for k in before) == 1          # exactly one approved fix was written
    at.sidebar.radio[0].set_value("Fix Review").run()
    next(b for b in at.button if b.label.startswith("❌")).click().run()
    assert not at.exception
    assert graph.get_state(cfg).next == ()
