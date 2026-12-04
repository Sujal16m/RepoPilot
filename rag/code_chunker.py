"""Split Python files into retrievable chunks (functions, methods, classes) using the AST."""
from __future__ import annotations

import config
from tools.code_parser import parse_definitions

FALLBACK_WINDOW = 40
FALLBACK_OVERLAP = 5


def _chunk(path: str, name: str, kind: str, start: int, end: int, code: str) -> dict:
    code = code[: config.MAX_CHUNK_CHARS]
    return {
        "text": f"# file: {path}\n# {kind}: {name}\n{code}",   # what gets embedded
        "code": code,                                          # what is shown to users / agents
        "metadata": {"file_path": path, "name": name, "start_line": start, "end_line": end, "chunk_type": kind},
    }


def chunk_file(path: str, source: str) -> list[dict]:
    """AST-based chunks; falls back to fixed line windows when the file cannot be parsed."""
    if not source.strip():
        return []
    defs = parse_definitions(source)
    lines = source.splitlines()
    if defs is None:
        chunks, step = [], FALLBACK_WINDOW - FALLBACK_OVERLAP
        for start in range(0, len(lines), step):
            block = lines[start:start + FALLBACK_WINDOW]
            if any(b.strip() for b in block):
                chunks.append(_chunk(path, f"lines {start + 1}-{start + len(block)}", "block",
                                     start + 1, start + len(block), "\n".join(block)))
        return chunks

    chunks = [_chunk(path, d.name, d.kind, d.start_line, d.end_line, d.source) for d in defs]
    # Module-level code (imports, constants, scripts) that sits outside any function/class.
    covered = {ln for d in defs if d.kind != "method" for ln in range(d.start_line, d.end_line + 1)}
    top = [(i, line) for i, line in enumerate(lines, 1) if i not in covered and line.strip()]
    if len(top) >= 3:
        chunks.append(_chunk(path, "<module>", "module", top[0][0], top[-1][0], "\n".join(l for _, l in top)))
    return chunks


def chunk_repository(files: dict[str, str]) -> list[dict]:
    chunks: list[dict] = []
    for path, source in files.items():
        chunks.extend(chunk_file(path, source))
    return chunks
