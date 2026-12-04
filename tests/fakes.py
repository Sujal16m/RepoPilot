"""A fake chat model so the workflow can be tested without Gemini. Replies depend on the prompt's TASK line."""
from __future__ import annotations

import json
from types import SimpleNamespace

from agents.llm import LLMClient

INV_TEST = ("from inventory import average_price\n\n\ndef test_normal():\n    assert average_price([10, 20, 30]) == 20\n\n\n"
            "def test_single_item():\n    assert average_price([5]) == 5\n")
PRICE_TEST = ("from pricing import apply_discount\n\n\ndef test_discount_at_ten():\n    assert apply_discount(100, 10) == 90\n\n\n"
              "def test_no_discount_below_ten():\n    assert apply_discount(100, 5) == 100\n")


class FakeChat:
    def __init__(self, files: dict[str, str], wrong_fix: bool = False, raise_error: Exception | None = None):
        self.files, self.wrong_fix, self.raise_error = files, wrong_fix, raise_error
        self.prompts: list[str] = []

    def _line(self, path: str, needle: str) -> int:
        return next(i for i, l in enumerate(self.files[path].splitlines(), 1) if needle in l)

    def invoke(self, prompt: str):
        self.prompts.append(prompt)
        if self.raise_error:
            raise self.raise_error
        if "TASK: BUG_ANALYSIS" in prompt:
            return SimpleNamespace(content="```json\n" + json.dumps([
                {"file": "inventory.py", "line": self._line("inventory.py", "len(prices) - 1"),
                 "description": "Average divides by n-1", "severity": "High",
                 "evidence": "return total / (len(prices) - 1)", "suggested_solution": "divide by len(prices)",
                 "confidence": 0.9},
                {"file": "pricing.py", "line": self._line("pricing.py", "qty > 10"),
                 "description": "Discount should start at 10 units", "severity": "Medium",
                 "evidence": "if qty > 10", "suggested_solution": "use >=", "confidence": 0.8},
                {"file": "inventory.py", "line": 1, "description": "low confidence", "severity": "Low",
                 "evidence": "x", "suggested_solution": "x", "confidence": 0.1},
                {"file": "does_not_exist.py", "line": 3, "description": "hallucinated file", "severity": "High",
                 "evidence": "x", "suggested_solution": "x", "confidence": 0.9}]) + "\n```")
        if "TASK: TEST_GENERATION" in prompt:
            return SimpleNamespace(content="```python\n" + (INV_TEST if "inventory.py" in prompt.split("Line:")[0] else PRICE_TEST) + "```")
        if "TASK: FIX_REVIEW" in prompt:
            if "pricing.py" in prompt.split("Failing test output")[0]:
                orig, fixed = "    if qty > 10:", "    if qty >= 10:"
            else:
                orig, fixed = "    return total / (len(prices) - 1)", "    return total / len(prices)"
            if self.wrong_fix:
                fixed = orig                              # a fix that changes nothing -> must fail verification
            return SimpleNamespace(content=f"<original>\n{orig}\n</original>\n<fixed>\n{fixed}\n</fixed>\n"
                                           "<explanation>Fixes the off-by-one.</explanation>\n<risks>none</risks>")
        return SimpleNamespace(content="[]")


def make_llm(files, **kw) -> LLMClient:
    return LLMClient(FakeChat(files, **kw), retries=0)
