"""Simple, bounded retrieval on top of the vector store. Retrieval is optional: failures return no context."""
from __future__ import annotations

import config


class Retriever:
    def __init__(self, store, top_k: int = config.RAG_TOP_K, max_chars: int = config.RAG_MAX_CONTEXT_CHARS,
                 min_similarity: float = config.RAG_MIN_SIMILARITY) -> None:
        self.store = store
        self.top_k = top_k
        self.max_chars = max_chars
        self.min_similarity = min_similarity
        self.log: list[dict] = []        # every retrieval is recorded for the RAG Explorer and the report
        self.errors: list[str] = []

    def retrieve(self, query: str, purpose: str = "", exclude_files: set[str] | None = None,
                 exclude_spans: list[tuple[str, int, int]] | None = None) -> list[dict]:
        """Return up to `top_k` relevant chunks, skipping chunks the agent already has in its prompt."""
        exclude_files = exclude_files or set()
        exclude_spans = exclude_spans or []
        try:
            hits = self.store.query(query, k=self.top_k * 3)
        except Exception as exc:                                # retrieval must never break the workflow
            self.errors.append(f"Retrieval failed: {exc}")
            hits = []
        chosen: list[dict] = []
        used = 0
        for h in hits:
            if h["score"] < self.min_similarity or h["file_path"] in exclude_files:
                continue
            if any(h["file_path"] == f and h["start_line"] <= e and s <= h["end_line"] for f, s, e in exclude_spans):
                continue
            if used + len(h["code"]) > self.max_chars:
                continue
            chosen.append(h)
            used += len(h["code"])
            if len(chosen) >= self.top_k:
                break
        self.log.append({"purpose": purpose, "query": query[:300],
                         "results": [{k: c[k] for k in ("file_path", "name", "start_line", "end_line", "score")}
                                     for c in chosen]})
        return chosen


def format_context(chunks: list[dict]) -> str:
    """Render retrieved chunks as prompt context."""
    if not chunks:
        return "(no additional repository context retrieved)"
    return "\n\n".join(f"### {c['file_path']} lines {c['start_line']}-{c['end_line']} ({c['name']})\n{c['code']}"
                       for c in chunks)
