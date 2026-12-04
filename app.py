"""RepoPilot - Streamlit interface.  Run with:  streamlit run app.py"""
from __future__ import annotations

import tempfile
import uuid
from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st
from langgraph.types import Command

import config
from agents.llm import LLMUnavailable, build_llm, list_available_models
from database.history import get_analysis, list_analyses
from graph.nodes import Deps
from graph.workflow import build_workflow
from rag.embeddings import embedding_status, get_embedder, preload_async
from rag.vector_store import CodeVectorStore
from tools.repo_scanner import ScanError, safe_extract_zip, scan_repository
from tools.report_generator import build_markdown, markdown_to_pdf

st.set_page_config(page_title="RepoPilot", page_icon="🧭", layout="wide")
config.ensure_dirs()

PAGES = ["Dashboard", "Upload Repository", "Bug Analysis", "RAG Explorer", "Test Results", "Fix Review", "Final Report"]
NODE_LABELS = {
    "scan_repo": "1. Repository scanned", "static_analysis": "2. Static analysis (AST + Ruff) done",
    "index_code": "3. Code indexed in ChromaDB", "bug_analyst": "4. Bug Analyst finished",
    "test_generator": "5. Tests generated", "run_tests": "6. Tests executed",
    "fix_reviewer": "7. Fix attempt reviewed", "human_approval": "8. Decision recorded",
    "apply_fix": "9. Approved fix applied", "regression_tests": "10. Regression tests run",
    "final_report": "11. Report generated",
}
SEV_COLORS = {"Critical": "🟣", "High": "🔴", "Medium": "🟠", "Low": "🟡"}
ss = st.session_state
for key, default in (("fast_mode", False), ("project", None), ("graph", None), ("cfg", None), ("state", {}), ("waiting", False),
                     ("pending", None), ("deps", None)):
    ss.setdefault(key, default)


# ------------------------------------------------------------------ workflow helpers
def current_embedder():
    """MiniLM normally; the lightweight embedder when Fast mode is switched on."""
    return get_embedder(force_fallback=ss.fast_mode)


if not ss.fast_mode:
    preload_async()          # load MiniLM in the background while the user uploads / reads


def refresh_state() -> None:
    """Copy the latest graph state (and any pending approval request) into session state."""
    snap = ss.graph.get_state(ss.cfg)
    ss.state = dict(snap.values)
    ss.waiting = bool(snap.next)
    ss.pending = None
    for task in snap.tasks:
        if task.interrupts:
            ss.pending = task.interrupts[0].value


def run_graph(payload) -> None:
    """Run (or resume) the LangGraph workflow while showing progress."""
    with st.status("Running RepoPilot workflow...", expanded=True) as status:
        try:
            for chunk in ss.graph.stream(payload, ss.cfg, stream_mode="updates"):
                for node in chunk:
                    if node in NODE_LABELS:
                        st.write("✅ " + NODE_LABELS[node])
            status.update(label="Workflow step complete", state="complete")
        except Exception as exc:                                   # noqa: BLE001 - show any failure to the user
            status.update(label="Workflow failed", state="error")
            st.error(f"{type(exc).__name__}: {exc}")
    refresh_state()


def start_analysis() -> None:
    try:
        llm = build_llm()
    except LLMUnavailable as exc:
        st.error(str(exc))
        return
    with st.spinner("Loading embedding model (first time only; use Fast mode in the sidebar to skip)..."):
        embedder = current_embedder()
    ss.deps = Deps(llm=llm, use_rag=True, embedder=embedder)
    ss.graph = build_workflow(ss.deps)
    ss.cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    ss.state, ss.pending = {}, None
    run_graph({"project_path": str(ss.project.root)})
    if ss.state.get("fatal_error"):
        st.error(ss.state["fatal_error"])


# ------------------------------------------------------------------ sidebar
def sidebar() -> str:
    st.sidebar.title("🧭 RepoPilot")
    st.sidebar.caption("AI-powered Python debugging assistant")
    page = st.sidebar.radio("Navigate", PAGES, label_visibility="collapsed")
    st.sidebar.divider()
    st.sidebar.write("**Gemini API key:** " + ("✅ set" if config.get_api_key() else "❌ missing"))
    st.sidebar.write("**Model:** " + (config.get_model_name() or "❌ GEMINI_MODEL not set"))
    st.sidebar.caption("Edit the `.env` file to change these (restart the app afterwards).")
    st.sidebar.divider()
    ss.fast_mode = st.sidebar.checkbox("⚡ Fast mode (lightweight embeddings)", value=ss.fast_mode,
                                       help="Skips the MiniLM model for instant start-up. Retrieval quality is lower.")
    if not ss.fast_mode:
        st.sidebar.caption({"ready": "Embedding model: ✅ loaded", "loading": "Embedding model: ⏳ loading in background...",
                            "idle": "Embedding model: not loaded yet"}[embedding_status()])
    if config.get_api_key() and st.sidebar.button("List models for my key"):
        try:
            st.sidebar.write(list_available_models())
        except LLMUnavailable as exc:
            st.sidebar.error(str(exc))
    if ss.project:
        st.sidebar.divider()
        st.sidebar.write(f"**Project:** {ss.project.name}")
    return page


# ------------------------------------------------------------------ pages
def page_dashboard() -> None:
    st.header("Dashboard")
    state = ss.state
    if state.get("bugs") is not None and state.get("project_name"):
        run = state.get("test_run") or {}
        st.subheader(f"Current analysis: {state['project_name']}")
        c = st.columns(5)
        c[0].metric("Python files", state.get("file_count", 0))
        c[1].metric("Potential bugs", len(state.get("bugs", [])))
        c[2].metric("Tests generated", len(state.get("tests", {})))
        c[3].metric("Tests passed", run.get("passed", 0))
        c[4].metric("Tests failed", run.get("failed", 0) + run.get("errors", 0))
        sev = Counter(b["severity"] for b in state.get("bugs", []))
        if sev:
            st.write("**Bugs by severity**")
            st.bar_chart(pd.Series({k: sev.get(k, 0) for k in ("Critical", "High", "Medium", "Low")}))
        if ss.waiting:
            st.info("A proposed fix is waiting for your decision on the **Fix Review** page.")
    else:
        st.info("No analysis in this session yet. Go to **Upload Repository** to start one.")

    st.subheader("Previous analyses")
    history = list_analyses()
    if not history:
        st.caption("History is empty.")
        return
    st.dataframe(pd.DataFrame(history), hide_index=True)
    choice = st.selectbox("Open a past analysis", [h["id"] for h in history],
                          format_func=lambda i: next(f"#{h['id']} - {h['project_name']} ({h['analysis_date']})"
                                                     for h in history if h["id"] == i))
    old = get_analysis(choice)
    if old:
        with st.expander("Report of the selected analysis"):
            st.markdown(old["report_markdown"] or "_no report stored_")


def page_upload() -> None:
    st.header("Upload Repository")
    st.caption("RepoPilot is meant for **trusted** local projects. Generated tests run in a temporary copy, but "
               "this is not a security sandbox.")
    tab_zip, tab_folder = st.tabs(["Upload ZIP", "Local folder"])
    with tab_zip:
        uploaded = st.file_uploader("ZIP file containing a Python project", type=["zip"])
        if uploaded and st.button("Extract and scan ZIP"):
            with tempfile.TemporaryDirectory() as tmp:
                zip_path = Path(tmp) / Path(uploaded.name).name
                zip_path.write_bytes(uploaded.getvalue())
                try:
                    ss.project = scan_repository(safe_extract_zip(zip_path))
                    ss.state, ss.graph = {}, None
                except ScanError as exc:
                    st.error(str(exc))
    with tab_folder:
        folder = st.text_input("Path to a local project folder", placeholder=r"C:\Users\me\my_project")
        st.caption("Note: approved fixes are written into this folder (a backup is kept in `.repopilot_backups`).")
        if st.button("Scan folder") and folder:
            try:
                ss.project = scan_repository(folder)
                ss.state, ss.graph = {}, None
            except ScanError as exc:
                st.error(str(exc))

    project = ss.project
    if not project:
        return
    st.success(f"**{project.name}**: {project.file_count} Python files detected")
    for warning in project.warnings:
        st.warning(warning)
    left, right = st.columns(2)
    with left:
        st.write("**Repository structure**")
        st.code(project.structure, language="text")
    with right:
        st.write("**Python files**")
        st.dataframe(pd.DataFrame({"file": list(project.files), "lines": [len(s.splitlines()) for s in project.files.values()]}),
                     hide_index=True)
    if st.button("🚀 Start analysis", type="primary"):
        start_analysis()
        if ss.state.get("bugs"):
            st.success("Analysis complete. Open **Bug Analysis**, **Test Results** and **Fix Review** in the sidebar.")
        elif ss.state and not ss.state.get("fatal_error"):
            st.info("No potential bugs were reported. See the **Final Report** page.")


def page_bugs() -> None:
    st.header("Bug Analysis")
    state = ss.state
    if not state:
        st.info("Run an analysis first.")
        return
    tab_ai, tab_static = st.tabs(["Potential bugs (AI)", "Static analysis warnings"])
    with tab_ai:
        bugs = state.get("bugs", [])
        if not bugs:
            st.info("The Bug Analyst reported no potential bugs.")
        else:
            df = pd.DataFrame([{"ID": b["id"], "File": b["file"], "Line": b["line"], "Severity": b["severity"],
                                "Confidence": b["confidence"], "Status": b["status"], "Description": b["description"]}
                               for b in bugs])
            st.dataframe(df, hide_index=True)
            selected_id = st.selectbox("Inspect a bug", [b["id"] for b in bugs])
            bug = next(b for b in bugs if b["id"] == selected_id)
            st.subheader(f"{SEV_COLORS.get(bug['severity'], '')} {bug['id']} - {bug['file']}:{bug['line']}")
            st.write(f"**Severity:** {bug['severity']}  |  **Confidence:** {bug['confidence']}  |  **Status:** {bug['status']}")
            st.write("**Description:**", bug["description"])
            st.write("**Evidence:**", bug["evidence"])
            for item in bug.get("static_evidence", []):
                st.caption("Static analysis: " + item)
            st.write("**Suggested solution:**", bug["suggested_solution"])
            source = state["files"].get(bug["file"], "")
            lo = max(0, bug["line"] - 6)
            st.code("\n".join(f"{i:>4}  {l}" for i, l in enumerate(source.splitlines()[lo:bug["line"] + 5], lo + 1)),
                    language="text")
    with tab_static:
        st.caption("Warnings from Python AST checks and Ruff. These are hints, not confirmed bugs.")
        findings = state.get("static_findings", [])
        if findings:
            st.dataframe(pd.DataFrame(findings), hide_index=True)
        else:
            st.success("No static-analysis warnings.")


def page_rag() -> None:
    st.header("RAG Explorer")
    project = ss.project
    if not project:
        st.info("Upload a repository first.")
        return
    embedder = current_embedder()
    store = CodeVectorStore(str(project.root), embedder=embedder)
    files = ss.state.get("files") or project.files
    stats = store.stats()
    st.caption(f"Embedding model in use: **{embedder.name}**")
    c = st.columns(3)
    c[0].metric("Indexed code chunks", stats["chunks"])
    c[1].metric("Indexed files", len(stats["files"]))
    if c[2].button("Rebuild index"):
        info = store.index(files, force=True)
        st.success(f"Index rebuilt: {info['chunks']} chunks")
        stats = store.stats()
    if c[2].button("Clear index"):
        store.clear()
        st.warning("Index cleared. It is rebuilt automatically at the next analysis.")
        stats = store.stats()
    with st.expander("Indexed files"):
        st.write(stats["files"] or "nothing indexed")
    query = st.text_input("Search the code index", placeholder="function that calculates the discount")
    if query:
        hits = store.query(query, k=config.RAG_TOP_K)
        if not hits:
            st.info("No results (is the repository indexed?).")
        for h in hits:
            st.write(f"**{h['file_path']}** lines {h['start_line']}-{h['end_line']} - `{h['name']}` ({h['chunk_type']}) - similarity {h['score']}")
            st.code(h["code"], language="python")
    st.subheader("Retrievals made during the analysis")
    log = ss.state.get("retrieval_log", [])
    if not log:
        st.caption("None yet.")
    for r in log:
        found = ", ".join(f"{x['file_path']}:{x['start_line']}-{x['end_line']}" for x in r["results"]) or "no relevant chunks"
        st.write(f"- **{r['purpose']}** → {found}")


def page_tests() -> None:
    st.header("Test Results")
    state = ss.state
    if not state.get("tests"):
        st.info("No generated tests yet.")
        return
    run = state.get("test_run") or {}
    c = st.columns(4)
    c[0].metric("Generated test files", len(state["tests"]))
    c[1].metric("Passed", run.get("passed", 0))
    c[2].metric("Failed", run.get("failed", 0))
    c[3].metric("Errors", run.get("errors", 0))
    st.subheader("Bug reproduction status")
    st.dataframe(pd.DataFrame([{"Bug": b["id"], "File": b["file"], "Line": b["line"], "Status": b["status"]}
                               for b in state["bugs"]]), hide_index=True)
    st.caption("A bug counts as *reproduced* only when a test written for the correct behaviour fails.")
    st.subheader("Test cases")
    if run.get("tests"):
        st.dataframe(pd.DataFrame(run["tests"])[["file", "name", "status", "message"]], hide_index=True,
                     )
    for bug_id, t in state["tests"].items():
        with st.expander(f"{t['file']} ({bug_id})"):
            st.code(t["code"], language="python")
    with st.expander("Raw pytest output"):
        st.code(run.get("output", ""), language="text")


def page_fix() -> None:
    st.header("Fix Review")
    state = ss.state
    fixes = state.get("fixes", {})
    if not fixes:
        st.info("No fixes have been proposed yet.")
        return
    pending = ss.pending
    if pending and ss.waiting:
        fix = pending["fix"]
        st.subheader(f"Proposed fix for {fix['bug_id']} in `{fix['file']}`")
        left, right = st.columns(2)
        left.write("**Original code**")
        left.code(fix["original_code"], language="python")
        right.write("**Proposed code**")
        right.code(fix["fixed_code"], language="python")
        st.write("**What changed and why:**", fix["explanation"])
        if fix.get("risks"):
            st.write("**Reviewer notes on possible risks:**", fix["risks"])
        with st.expander("Unified diff"):
            st.code(fix["diff"], language="diff")
        run = fix["test_run"]
        passed = [t["name"] for t in run["tests"] if t["status"] == "passed"]
        failed = [t["name"] for t in run["tests"] if t["status"] in ("failed", "error")]
        c = st.columns(3)
        c[0].metric("Tests passed after fix", len(passed))
        c[1].metric("Tests failing after fix", len(failed))
        c[2].metric("Regressions", len(fix["regressions"]))
        if failed:
            st.caption("Still failing (belong to other bugs): " + ", ".join(failed))
        st.success("Verified in a temporary copy: this bug's tests pass and nothing that passed before now fails.")
        st.warning("Nothing has been changed in your project yet. A backup is saved before applying.")
        a, b, c3 = st.columns(3)
        if a.button("✅ Approve and Apply Fix", type="primary"):
            run_graph(Command(resume="approve"))
            st.rerun()
        if b.button("❌ Reject Fix"):
            run_graph(Command(resume="reject"))
            st.rerun()
        if c3.button("⏹ Stop workflow"):
            run_graph(Command(resume="stop"))
            st.rerun()
    elif ss.waiting is False and state.get("analysis_id"):
        st.success("Workflow finished. No fix is waiting for approval.")
    st.subheader("All fix proposals")
    for bug_id, f in fixes.items():
        with st.expander(f"{bug_id} - {f['status']} (attempts: {f.get('attempt', 1)})"):
            st.write(f["explanation"] or "_no explanation_")
            if f.get("failure_reason"):
                st.warning(f["failure_reason"])
            if f.get("diff"):
                st.code(f["diff"], language="diff")
            if f.get("backup"):
                st.caption(f"Original saved at: {f['backup']}")
    if state.get("regression_run"):
        r = state["regression_run"]
        st.subheader("Regression run after the last applied fix")
        st.write(f"{r['passed']} passed, {r['failed']} failed, {r['errors']} errors")


def page_report() -> None:
    st.header("Final Report")
    state = ss.state
    if not state.get("project_name"):
        st.info("Run an analysis first.")
        return
    if ss.waiting:
        st.warning("The workflow is paused waiting for your decision; this is a preview of the report so far.")
    markdown = state.get("report_markdown") or build_markdown(state)
    c = st.columns(2)
    c[0].download_button("⬇ Download Markdown", markdown, file_name=f"RepoPilot_{state['project_name']}.md",
                         mime="text/markdown")
    try:
        c[1].download_button("⬇ Download PDF", markdown_to_pdf(markdown), file_name=f"RepoPilot_{state['project_name']}.pdf",
                             mime="application/pdf")
    except Exception as exc:                                       # noqa: BLE001
        c[1].caption(f"PDF export unavailable: {exc}")
    st.markdown(markdown)


PAGE_FUNCS = {"Dashboard": page_dashboard, "Upload Repository": page_upload, "Bug Analysis": page_bugs,
              "RAG Explorer": page_rag, "Test Results": page_tests, "Fix Review": page_fix, "Final Report": page_report}
PAGE_FUNCS[sidebar()]()
