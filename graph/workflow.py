"""Builds the LangGraph StateGraph that connects the nodes."""
from __future__ import annotations

from functools import partial

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from graph import nodes, routing
from graph.state import RepoPilotState


def build_workflow(deps: nodes.Deps, checkpointer=None):
    """Return a compiled graph. A checkpointer is required for the human-approval pause (default: in memory)."""
    g = StateGraph(RepoPilotState)
    for name, fn in [("scan_repo", nodes.scan_repo), ("static_analysis", nodes.static_analysis),
                     ("index_code", nodes.index_code), ("bug_analyst", nodes.bug_analyst),
                     ("test_generator", nodes.test_generator), ("run_tests", nodes.run_tests),
                     ("fix_reviewer", nodes.fix_reviewer), ("human_approval", nodes.human_approval),
                     ("apply_fix", nodes.apply_fix), ("regression_tests", nodes.regression_tests),
                     ("final_report", nodes.final_report)]:
        g.add_node(name, partial(fn, deps=deps))

    g.add_edge(START, "scan_repo")
    g.add_conditional_edges("scan_repo", routing.after_scan, ["static_analysis", "final_report"])
    g.add_edge("static_analysis", "index_code")
    g.add_edge("index_code", "bug_analyst")
    g.add_conditional_edges("bug_analyst", routing.after_bug_analyst, ["test_generator", "final_report"])
    g.add_conditional_edges("test_generator", routing.after_test_generation, ["run_tests", "final_report"])
    g.add_conditional_edges("run_tests", routing.after_run_tests, ["fix_reviewer", "final_report"])
    g.add_conditional_edges("fix_reviewer", routing.after_fix_attempt,
                            ["fix_reviewer", "human_approval", "final_report"])
    g.add_conditional_edges("human_approval", routing.after_approval,
                            ["apply_fix", "human_approval", "final_report"])
    g.add_edge("apply_fix", "regression_tests")
    g.add_conditional_edges("regression_tests", routing.after_regression, ["human_approval", "final_report"])
    g.add_edge("final_report", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())
