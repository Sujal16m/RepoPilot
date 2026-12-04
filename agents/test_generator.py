"""Agent 2 - Test Generator: writes pytest tests that should FAIL if the suspected bug is real."""
from __future__ import annotations

from agents.llm import LLMClient, extract_code_block, render_prompt
from rag.retriever import Retriever, format_context
from tools.code_parser import find_enclosing_definition, module_name_for
from tools.test_runner import validate_test_code


def generate_test(bug: dict, files: dict[str, str], llm: LLMClient,
                  retriever: Retriever | None = None) -> tuple[str | None, str | None]:
    """Return (test_code, error). `error` explains why no usable test was produced."""
    source = files[bug["file"]]
    definition = find_enclosing_definition(source, bug["line"])
    func_src = definition.source if definition else "\n".join(source.splitlines()[max(0, bug["line"] - 10):bug["line"] + 10])
    has_src = any(p.startswith("src/") for p in files)
    module = module_name_for(bug["file"], has_src)

    context = "(RAG disabled)"
    if retriever is not None:
        # Dependencies: look for the functions that the function under test calls.
        names = " ".join(definition.calls) if definition else ""
        chunks = retriever.retrieve(f"{bug['description']} {names} {bug.get('function') or ''}",
                                    purpose=f"test generation for {bug['id']}: dependencies",
                                    exclude_spans=[(bug["file"], definition.start_line, definition.end_line)]
                                    if definition else None)
        context = format_context(chunks)
    prompt = render_prompt("test_generation", bug_id=bug["id"], file=bug["file"], line=bug["line"],
                           import_hint=f"from {module} import <name>", description=bug["description"],
                           evidence=bug["evidence"], function_source=func_src, context=context)
    code = extract_code_block(llm.ask(prompt))
    problem = validate_test_code(code)
    return (None, problem) if problem else (code, None)
