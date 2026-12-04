"""Local text embeddings.

Primary:  Sentence Transformers `all-MiniLM-L6-v2` (runs locally, free; the model is downloaded once).
Fallback: a small deterministic hashing embedder, used ONLY when sentence-transformers or the model
          is unavailable (e.g. no internet on first run). It is much weaker than MiniLM but needs no
          downloads, so the app and the tests keep working offline. `embedder.name` always tells which is active.
"""
from __future__ import annotations

import math
import os
import re
import threading
import zlib

import config

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*|\d+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


class HashingEmbedder:
    """Bag-of-words (+ bigrams) hashed into a fixed-size, L2-normalised vector."""
    name = "hashing-fallback"
    slug = "hash"
    dim = 384

    @staticmethod
    def _tokens(text: str) -> list[str]:
        out: list[str] = []
        for word in _TOKEN_RE.findall(text):
            out.extend(p.lower() for p in _CAMEL_RE.findall(word))   # split camelCase / snake_case parts
        return out

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            toks = self._tokens(text)
            feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            counts: dict[str, int] = {}
            for f in feats:
                counts[f] = counts.get(f, 0) + 1
            for feat, c in counts.items():
                h = zlib.crc32(feat.encode())
                vec[h % self.dim] += (1 if (h >> 16) & 1 else -1) * (1 + math.log(c))
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


class MiniLMEmbedder:
    """Wrapper around sentence-transformers."""
    slug = "minilm"

    def __init__(self) -> None:
        from sentence_transformers import SentenceTransformer  # imported lazily: heavy dependency
        try:
            # Already downloaded? Load straight from disk, skipping slow network checks to huggingface.co.
            self._model = SentenceTransformer(config.EMBEDDING_MODEL, local_files_only=True)
        except Exception:
            self._model = SentenceTransformer(config.EMBEDDING_MODEL)   # first run: download once
        self.name = config.EMBEDDING_MODEL

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self._model.encode(texts, normalize_embeddings=True, show_progress_bar=False).tolist()


_cached = None
_lock = threading.Lock()
_thread: threading.Thread | None = None


def get_embedder(force_fallback: bool = False):
    """Return the best available embedder (cached, thread-safe).

    Set REPOPILOT_EMBEDDINGS=hash or pass force_fallback=True for the fast, lightweight fallback.
    """
    global _cached
    if force_fallback or os.getenv("REPOPILOT_EMBEDDINGS", "").lower() == "hash":
        return HashingEmbedder()
    with _lock:
        if _cached is None:
            try:
                _cached = MiniLMEmbedder()
            except Exception:    # ImportError, no internet, corrupt cache ... -> degrade gracefully
                _cached = HashingEmbedder()
        return _cached


def preload_async() -> None:
    """Start loading the embedding model in a background thread (safe to call on every UI rerun)."""
    global _thread
    if _cached is not None or (_thread is not None and _thread.is_alive()):
        return
    _thread = threading.Thread(target=get_embedder, daemon=True)
    _thread.start()


def embedding_status() -> str:
    """'ready' once the model is loaded, 'loading' while the background thread works, else 'idle'."""
    if _cached is not None:
        return "ready"
    return "loading" if _thread is not None and _thread.is_alive() else "idle"
