"""Benchmark runner.  Usage (from the project root):

    python -m evaluation.run_evaluation                 # validate benchmark + config 1 (+ 2 and 3 if a Gemini key is set)
    python -m evaluation.run_evaluation --configs 1     # only Ruff/AST
    python -m evaluation.run_evaluation --limit 5 --sleep 4   # first 5 cases, pause 4 s between cases (free-tier friendly)

Configurations
    1  Ruff + AST checks only (no LLM)
    2  Gemini bug analysis WITHOUT RAG (one analysis call per case)
    3  Full RepoPilot workflow WITH RAG (analysis, tests, test execution, fix proposal; the fix is NOT applied)

Nothing is simulated: configs 2 and 3 are skipped (and reported as skipped) when no Gemini key/model is configured.
"""
from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import time
import uuid
from pathlib import Path

import config
from evaluation.benchmark_cases import CASES
from tools.code_parser import parse_definitions
from tools.static_analysis import analyze_static
from tools.test_runner import run_pytest

RESULTS_DIR = Path(__file__).parent / "results"
GT = "test_ground_truth.py"


def materialize(case: dict, root: Path) -> dict[str, str]:
    files = {"target.py": case["code"], **case["extra_files"]}
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return files


def bug_span(case: dict) -> tuple[int, int]:
    d = next(d for d in parse_definitions(case["code"]) if d.name == case["bug_function"])
    return d.start_line, d.end_line


def in_bug(case: dict, file: str, line: int) -> bool:
    lo, hi = bug_span(case)
    return file == "target.py" and lo <= line <= hi


def ground_truth(project: Path, case: dict, new_source: str | None = None) -> dict:
    """Run the ground-truth tests; returns whether the bug tests pass and whether clean tests pass."""
    run = run_pytest(project, {GT: case["test"]}, overrides={"target.py": new_source} if new_source else None,
                     include_repo_tests=False)
    bug = [t for t in run["tests"] if "test_bug_" in t["name"]]
    clean = [t for t in run["tests"] if "test_clean_" in t["name"]]
    return {"bug_pass": bool(bug) and all(t["status"] == "passed" for t in bug),
            "clean_pass": bool(clean) and all(t["status"] == "passed" for t in clean)}


def validate_benchmark() -> dict:
    """Prove the benchmark itself is sound: bug tests fail on buggy code and pass on the reference fix."""
    rows = []
    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            materialize(case, project)
            before = ground_truth(project, case)
            fixed = case["code"].replace(case["fix_old"], case["fix_new"], 1)
            after = ground_truth(project, case, fixed)
        ok = (not before["bug_pass"]) and before["clean_pass"] and after["bug_pass"] and after["clean_pass"] \
            and fixed != case["code"]
        rows.append({"id": case["id"], "valid": ok})
    return {"cases": len(rows), "valid": sum(r["valid"] for r in rows), "invalid_ids": [r["id"] for r in rows if not r["valid"]]}


def _prf(tp_cases: int, total_findings: int, total_cases: int) -> dict:
    return {"precision": round(tp_cases / total_findings, 3) if total_findings else None,
            "recall": round(tp_cases / total_cases, 3) if total_cases else None}


def eval_config1(cases: list[dict]) -> dict:
    tp = findings = 0
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            files = materialize(case, Path(tmp))
            found, _ = analyze_static(Path(tmp), files)
        findings += len(found)
        tp += any(in_bug(case, f["file"], f["line"]) for f in found)
    return {"name": "Ruff + AST only", "cases": len(cases), "findings": findings, "cases_detected": tp,
            **_prf(tp, findings, len(cases)), "api_calls_per_case": 0}


def eval_config2(cases: list[dict], llm, sleep: float) -> dict:
    from agents.bug_analyst import analyze_bugs
    tp = findings = 0
    start_calls = llm.calls
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            files = materialize(case, Path(tmp))
            static, _ = analyze_static(Path(tmp), files)
            bugs = analyze_bugs(files, static, llm, retriever=None)
        findings += len(bugs)
        tp += any(in_bug(case, b["file"], b["line"]) for b in bugs)
        time.sleep(sleep)
    return {"name": "Gemini without RAG (analysis only)", "cases": len(cases), "findings": findings, "cases_detected": tp,
            **_prf(tp, findings, len(cases)), "api_calls_per_case": round((llm.calls - start_calls) / len(cases), 2)}


def eval_config3(cases: list[dict], llm, sleep: float) -> dict:
    from graph.nodes import Deps
    from graph.workflow import build_workflow
    from rag.embeddings import get_embedder
    embedder = get_embedder()
    tp = findings = confirmed_findings = confirmed_tp = 0
    tests_ran = reproduced = fix_attempted = fix_ok = regress = 0
    start_calls = llm.calls
    for case in cases:
        work = Path(tempfile.mkdtemp(prefix="rp_eval_"))
        try:
            project = work / "project"
            project.mkdir()
            materialize(case, project)
            deps = Deps(llm=llm, use_rag=True, embedder=embedder, persist_dir=work / "chroma",
                        db_path=work / "h.db", reports_dir=work / "reports")
            graph = build_workflow(deps)
            cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
            graph.invoke({"project_path": str(project)}, cfg)          # stops at human approval; nothing is applied
            state = graph.get_state(cfg).values
            bugs = state.get("bugs", [])
            findings += len(bugs)
            hits = [b for b in bugs if in_bug(case, b["file"], b["line"])]
            tp += bool(hits)
            confirmed = [b for b in bugs if b.get("repro") == "reproduced"]
            confirmed_findings += len(confirmed)
            confirmed_tp += any(in_bug(case, b["file"], b["line"]) for b in confirmed)
            for b in hits[:1]:
                tests_ran += b.get("repro") in ("reproduced", "not_reproduced")
                reproduced += b.get("repro") == "reproduced"
                fix = state.get("fixes", {}).get(b["id"])
                if fix:
                    fix_attempted += 1
                    if fix.get("new_source"):
                        gt = ground_truth(project, case, fix["new_source"])
                        fix_ok += gt["bug_pass"]
                        regress += not gt["clean_pass"]
        finally:
            shutil.rmtree(work, ignore_errors=True)
        time.sleep(sleep)
    return {"name": "Full RepoPilot (RAG + tests + fixes)", "cases": len(cases), "findings": findings, "cases_detected": tp,
            **_prf(tp, findings, len(cases)),
            "confirmed_findings": confirmed_findings,
            "precision_of_test_confirmed_findings": round(confirmed_tp / confirmed_findings, 3) if confirmed_findings else None,
            "test_execution_success_rate": round(tests_ran / tp, 3) if tp else None,
            "bug_reproduction_rate": round(reproduced / tp, 3) if tp else None,
            "fixes_attempted": fix_attempted, "fix_success_rate": round(fix_ok / fix_attempted, 3) if fix_attempted else None,
            "regression_rate": round(regress / fix_attempted, 3) if fix_attempted else None,
            "api_calls_per_case": round((llm.calls - start_calls) / len(cases), 2)}


def to_markdown(results: dict) -> str:
    out = ["# RepoPilot evaluation results", f"_Run: {results['timestamp']} | model: {results.get('model') or 'n/a'} | "
           f"embedder for RAG: {results.get('embedder') or 'n/a'}_", "",
           f"Benchmark integrity: {results['validation']['valid']}/{results['validation']['cases']} cases valid "
           f"(bug test fails on buggy code, passes on reference fix).", ""]
    for key in ("config1", "config2", "config3"):
        r = results.get(key)
        if r is None:
            continue
        out.append(f"## {key}")
        if r.get("skipped"):
            out += [f"**SKIPPED:** {r['skipped']}", ""]
            continue
        out += [f"**{r['name']}**", ""] + [f"- {k}: {v}" for k, v in r.items() if k != "name"] + [""]
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--configs", nargs="+", type=int, default=[1, 2, 3], choices=[1, 2, 3])
    parser.add_argument("--limit", type=int, default=None, help="only the first N cases")
    parser.add_argument("--sleep", type=float, default=0.0, help="seconds to wait between cases (free-tier rate limits)")
    args = parser.parse_args()
    cases = CASES[: args.limit] if args.limit else CASES

    results: dict = {"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "model": config.get_model_name(),
                     "cases_run": len(cases)}
    print("Validating benchmark ...")
    results["validation"] = validate_benchmark()
    print("  ", results["validation"])

    if 1 in args.configs:
        print("Config 1: Ruff + AST ...")
        results["config1"] = eval_config1(cases)
    llm = None
    if {2, 3} & set(args.configs):
        from agents.llm import LLMUnavailable, build_llm
        try:
            llm = build_llm()
        except LLMUnavailable as exc:
            for n in (2, 3):
                if n in args.configs:
                    results[f"config{n}"] = {"skipped": f"no live Gemini access ({exc})"}
    try:
        if llm and 2 in args.configs:
            print("Config 2: Gemini without RAG ...")
            results["config2"] = eval_config2(cases, llm, args.sleep)
        if llm and 3 in args.configs:
            print("Config 3: full RepoPilot ...")
            from rag.embeddings import get_embedder
            results["embedder"] = get_embedder().name
            results["config3"] = eval_config3(cases, llm, args.sleep)
    except Exception as exc:                                      # quota etc.: keep partial results, say so
        results["aborted"] = f"{type(exc).__name__}: {exc}"
        print("Evaluation aborted:", results["aborted"])

    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    (RESULTS_DIR / "results.md").write_text(to_markdown(results), encoding="utf-8")
    print(to_markdown(results))


if __name__ == "__main__":
    main()
