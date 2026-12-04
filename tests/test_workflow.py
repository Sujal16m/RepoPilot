import os
import shutil
from pathlib import Path

import pytest
from langgraph.types import Command

os.environ["REPOPILOT_EMBEDDINGS"] = "hash"

from database.history import get_analysis
from graph.nodes import Deps
from graph.workflow import build_workflow
from tests.fakes import FakeChat, make_llm
from tools.repo_scanner import scan_repository

SAMPLE = Path(__file__).parent / "sample_projects" / "inventory_app"


@pytest.fixture()
def env(tmp_path):
    project = tmp_path / "inventory_app"
    shutil.copytree(SAMPLE, project)
    files = scan_repository(project).files

    def start(llm=None, use_rag=True):
        llm = llm or make_llm(files)
        deps = Deps(llm=llm, use_rag=use_rag, persist_dir=tmp_path / "chroma", db_path=tmp_path / "h.sqlite3",
                    reports_dir=tmp_path / "reports")
        graph = build_workflow(deps)
        cfg = {"configurable": {"thread_id": "t1"}}
        result = graph.invoke({"project_path": str(project)}, cfg)
        return graph, cfg, result, deps
    return project, start, tmp_path


def test_full_flow_approve_one_reject_other(env):
    project, start, tmp = env
    graph, cfg, result, deps = start()
    assert "__interrupt__" in result and graph.get_state(cfg).next == ("human_approval",)
    state = graph.get_state(cfg).values
    assert state["file_count"] == 3 and len(state["bugs"]) == 2          # low-confidence + hallucinated dropped
    assert {b["repro"] for b in state["bugs"]} == {"reproduced"}
    assert state["rag_info"]["status"] == "indexed" and state["retrieval_log"]
    before_inv = (project / "inventory.py").read_text()
    before_price = (project / "pricing.py").read_text()
    assert "n/a" not in state["static_findings"].__repr__()
    # NOTHING is modified before approval
    assert (project / "inventory.py").read_text() == before_inv

    first = result["__interrupt__"][0].value["bug_id"]
    result = graph.invoke(Command(resume="approve"), cfg)
    assert "__interrupt__" in result                                         # second fix awaits a decision
    second = result["__interrupt__"][0].value["bug_id"]
    assert first != second
    final = graph.invoke(Command(resume="reject"), cfg)
    assert graph.get_state(cfg).next == ()

    fixes = final["fixes"]
    assert fixes[first]["status"] == "applied" and fixes[second]["status"] == "rejected"
    changed = [p for p in ("inventory.py", "pricing.py")
               if (project / p).read_text() != {"inventory.py": before_inv, "pricing.py": before_price}[p]]
    assert changed == [fixes[first]["file"]]                                 # rejected fix left untouched
    assert Path(fixes[first]["backup"]).exists()
    assert final["regression_run"]["failed"] == 1                            # the rejected bug still fails
    assert any("Fixed" in b["status"] for b in final["bugs"])
    saved = get_analysis(final["analysis_id"], tmp / "h.sqlite3")
    assert saved["fixes_applied"] == 1 and Path(final["report_path"]).exists()
    assert "Applied fixes" in final["report_markdown"]


def test_user_can_stop_before_any_fix_is_applied(env):
    project, start, tmp = env
    original = {p.name: p.read_text() for p in project.glob("*.py")}
    graph, cfg, result, deps = start()
    final = graph.invoke(Command(resume="stop"), cfg)
    assert {p.name: p.read_text() for p in project.glob("*.py")} == original
    assert all(f["status"] == "rejected" for f in final["fixes"].values())
    assert final["report_markdown"]


def test_bad_fix_gets_two_attempts_then_fails_verification(env):
    project, start, tmp = env
    files = scan_repository(project).files
    graph, cfg, result, deps = start(llm=make_llm(files, wrong_fix=True))
    assert "__interrupt__" not in result                                     # nothing verified -> nothing to approve
    assert all(f["status"] == "failed_verification" and f["attempt"] == 2 for f in result["fixes"].values())
    assert result["analysis_id"]


def test_missing_api_key_or_quota_is_reported(env):
    project, start, tmp = env
    files = scan_repository(project).files
    llm = make_llm(files)
    llm.chat_model = FakeChat(files, raise_error=RuntimeError("429 quota exceeded"))
    llm.backoff = 0
    graph, cfg, result, deps = start(llm=llm)
    assert "quota" in result["fatal_error"].lower() and result["bugs"] == []
    assert "quota" in result["report_markdown"].lower()


def test_empty_repository_ends_with_error_report(tmp_path):
    (tmp_path / "empty").mkdir()
    deps = Deps(llm=None, persist_dir=tmp_path / "c", db_path=tmp_path / "h.db", reports_dir=tmp_path / "r")
    result = build_workflow(deps).invoke({"project_path": str(tmp_path / "empty")}, {"configurable": {"thread_id": "e"}})
    assert "No Python files" in result["fatal_error"] and result["report_markdown"]


def test_workflow_runs_without_rag(env):
    project, start, tmp = env
    graph, cfg, result, deps = start(use_rag=False)
    assert graph.get_state(cfg).values["rag_info"]["status"] == "disabled" and "__interrupt__" in result
