"""ChromaDB wrapper: one persistent collection per repository (and per embedder)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import chromadb

import config
from rag.code_chunker import chunk_repository
from rag.embeddings import get_embedder
from tools.repo_scanner import compute_fingerprint

BATCH = 100


class CodeVectorStore:
    def __init__(self, repo_id: str, persist_dir: Path | None = None, embedder=None) -> None:
        self.embedder = embedder or get_embedder()
        persist = Path(persist_dir or config.CHROMA_DIR)
        persist.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(persist))
        digest = hashlib.sha1(str(repo_id).encode()).hexdigest()[:16]
        self.name = f"repo_{digest}_{self.embedder.slug}"   # embedder in the name: vectors are not interchangeable

    # -- helpers ---------------------------------------------------------------
    def _get(self):
        try:
            return self._client.get_collection(self.name)
        except Exception:
            return None

    def _create(self, fingerprint: str):
        return self._client.create_collection(
            self.name, metadata={"hnsw:space": "cosine", "fingerprint": fingerprint, "embedder": self.embedder.name})

    # -- public API -------------------------------------------------------------
    def index(self, files: dict[str, str], force: bool = False) -> dict:
        """Index the repository. Skips work when the code has not changed (no duplicate indexing)."""
        fingerprint = compute_fingerprint(files)
        existing = self._get()
        if existing is not None and not force and (existing.metadata or {}).get("fingerprint") == fingerprint \
                and existing.count() > 0:
            return {"status": "up_to_date", "chunks": existing.count(), "embedder": self.embedder.name}
        if existing is not None:
            self._client.delete_collection(self.name)         # code changed -> rebuild from scratch
        chunks = chunk_repository(files)
        if not chunks:
            return {"status": "empty", "chunks": 0, "embedder": self.embedder.name}
        collection = self._create(fingerprint)
        seen: dict[str, int] = {}
        ids, docs, metas = [], [], []
        for c in chunks:
            m = c["metadata"]
            base = f"{m['file_path']}:{m['start_line']}-{m['end_line']}:{m['name']}"
            seen[base] = seen.get(base, 0) + 1
            ids.append(base if seen[base] == 1 else f"{base}#{seen[base]}")
            docs.append(c["code"])
            metas.append(m)
        texts = [c["text"] for c in chunks]
        for i in range(0, len(ids), BATCH):
            collection.add(ids=ids[i:i + BATCH], documents=docs[i:i + BATCH], metadatas=metas[i:i + BATCH],
                           embeddings=self.embedder.embed(texts[i:i + BATCH]))
        return {"status": "indexed", "chunks": len(ids), "embedder": self.embedder.name}

    def query(self, text: str, k: int = config.RAG_TOP_K) -> list[dict]:
        collection = self._get()
        if collection is None or collection.count() == 0 or not text.strip():
            return []
        res = collection.query(query_embeddings=self.embedder.embed([text]),
                               n_results=min(k, collection.count()),
                               include=["documents", "metadatas", "distances"])
        out = []
        for doc, meta, dist in zip(res["documents"][0], res["metadatas"][0], res["distances"][0]):
            out.append({**meta, "code": doc, "score": round(1.0 - float(dist), 4)})   # cosine similarity
        return out

    def stats(self) -> dict:
        collection = self._get()
        if collection is None:
            return {"chunks": 0, "files": [], "embedder": self.embedder.name, "indexed": False}
        data = collection.get(include=["metadatas"])
        files = sorted({m["file_path"] for m in data["metadatas"]})
        return {"chunks": collection.count(), "files": files, "embedder": self.embedder.name, "indexed": True}

    def clear(self) -> None:
        if self._get() is not None:
            self._client.delete_collection(self.name)
