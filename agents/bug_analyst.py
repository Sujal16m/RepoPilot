"""Agent 1 - Bug Analyst: asks Gemini for real bugs, using AST/Ruff hints and RAG context."""
from __future__ import annotations

import config
from agents.llm import LLMClient, extract_json, render_prompt
from rag.retriever import Retriever, format_context
from tools.code_parser import find_enclosing_definition, with_line_numbers

SEVERITIES = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}


def _batches(files: dict[str, str]) -> list[dict[str, str]]:
    """Group files so that each LLM call stays under the prompt-size limit."""
    batches, current, size = [], {}, 0
    for path, src in files.items():
        src = src[: config.MAX_ANALYSIS_PROMPT_CHARS]
        if current and size + len(src) > config.MAX_ANALYSIS_PROMPT_CHARS:
            batches.append(current)
            current, size = {}, 0
        current[path] = src
        size += len(src)
    if current:
        batches.append(current)
    return batches[: config.MAX_ANALYSIS_CALLS]


def _normalize(item: dict, files: dict[str, str]) -> dict | None:
    """Validate one finding from the model; drop anything that does not refer to real code."""
    try:
        path = str(item["file"]).replace("\\", "/").lstrip("./")
        line = int(item["line"])
        confidence = max(0.0, min(1.0, float(item.get("confidence", 0.5))))
    except (KeyError, TypeError, ValueError):
        return None
    if path not in files or not (1 <= line <= len(files[path].splitlines())):
        return None
    if confidence < config.MIN_CONFIDENCE:
        return None
    definition = find_enclosing_definition(files[path], line)
    return {
        "file": path, "line": line,
        "function": definition.name if definition else None,
        "description": str(item.get("description", "")).strip(),
        "severity": SEVERITIES.get(str(item.get("severity", "")).lower(), "Medium"),
        "evidence": str(item.get("evidence", "")).strip(),
        "suggested_solution": str(item.get("suggested_solution", "")).strip(),
        "confidence": round(confidence, 2),
    }


def analyze_bugs(files: dict[str, str], static_findings: list[dict], llm: LLMClient,
                 retriever: Retriever | None = None) -> list[dict]:
    """Return structured, de-duplicated findings (status 'Unverified' until a test reproduces them)."""
    bugs: list[dict] = []
    for batch in _batches(files):
        static = [f for f in static_findings if f["file"] in batch]
        static_text = "\n".join(f"- {f['file']}:{f['line']} [{f['tool']} {f['code']}] {f['message']}"
                                for f in static[:25]) or "(none)"
        context = "(RAG disabled)"
        if retriever is not None:
            query = " ".join([f["message"] for f in static[:5]] +
                             [p for p in batch])[:400] or "bug"
            chunks = retriever.retrieve(query, purpose="bug analysis: related code",
                                        exclude_files=set(batch))
            context = format_context(chunks)
        prompt = render_prompt("bug_analysis", static=static_text, context=context,
                               files="\n\n".join(f"=== {p} ===\n{with_line_numbers(s)}" for p, s in batch.items()))
        reply = llm.ask(prompt)
        try:
            items = extract_json(reply)
        except ValueError:
            continue                                  # unusable reply: skip this batch, keep the rest
        for item in items if isinstance(items, list) else []:
            finding = _normalize(item, files) if isinstance(item, dict) else None
            if finding is None:
                continue
            # De-duplicate: same file and nearly the same line.
            if any(b["file"] == finding["file"] and abs(b["line"] - finding["line"]) <= 1 for b in bugs):
                continue
            finding["static_evidence"] = [f"{f['tool']} {f['code']} (line {f['line']}): {f['message']}"
                                          for f in static if f["file"] == finding["file"]
                                          and abs(f["line"] - finding["line"]) <= 3]
            bugs.append(finding)

    order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    bugs.sort(key=lambda b: (order[b["severity"]], -b["confidence"]))
    for i, bug in enumerate(bugs, 1):
        bug["id"] = f"BUG-{i:03d}"
        bug["status"] = "Unverified"
    return bugs
