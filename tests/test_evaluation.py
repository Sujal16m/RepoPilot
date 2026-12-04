"""Checks the evaluation PLUMBING with an oracle fake model. These numbers are NOT evaluation results."""
import json
import os
from types import SimpleNamespace

os.environ["REPOPILOT_EMBEDDINGS"] = "hash"

from agents.llm import LLMClient
from evaluation import run_evaluation as ev
from evaluation.benchmark_cases import CASES


class Oracle:
    def invoke(self, prompt):
        case = next(c for c in CASES if f"def {c['bug_function']}(" in prompt)
        if "TASK: BUG_ANALYSIS" in prompt:
            line = ev.bug_span(case)[0] + 1
            return SimpleNamespace(content=json.dumps([{"file": "target.py", "line": line, "description": "d", "severity": "High",
                                                        "evidence": "e", "suggested_solution": "s", "confidence": 0.9}]))
        if "TASK: TEST_GENERATION" in prompt:
            return SimpleNamespace(content="```python\n" + case["test"] + "```")
        return SimpleNamespace(content=f"<original>\n{case['fix_old']}\n</original>\n<fixed>\n{case['fix_new']}\n</fixed>"
                                       "<explanation>x</explanation><risks>none</risks>")


def test_benchmark_is_valid_and_has_enough_cases():
    assert len(CASES) >= 20
    result = ev.validate_benchmark()
    assert result["valid"] == result["cases"] == len(CASES), result["invalid_ids"]


def test_config1_runs():
    r = ev.eval_config1(CASES[:4])
    assert r["cases"] == 4 and r["api_calls_per_case"] == 0


def test_config2_and_3_plumbing():
    llm = LLMClient(Oracle(), retries=0)
    subset = [CASES[0], CASES[16], CASES[20]]
    r2 = ev.eval_config2(subset, llm, 0)
    assert r2["cases_detected"] == 3 and r2["api_calls_per_case"] == 1
    r3 = ev.eval_config3(subset, llm, 0)
    assert r3["bug_reproduction_rate"] == 1.0 and r3["fix_success_rate"] == 1.0 and r3["regression_rate"] == 0.0
    assert r3["api_calls_per_case"] == 3
