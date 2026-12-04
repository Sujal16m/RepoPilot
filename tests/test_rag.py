import os

os.environ["REPOPILOT_EMBEDDINGS"] = "hash"      # keep unit tests offline and fast

from rag.code_chunker import chunk_file
from rag.embeddings import get_embedder
from rag.retriever import Retriever, format_context
from rag.vector_store import CodeVectorStore

FILES = {
    "cart.py": "import os\n\nclass Cart:\n    def total_price(self):\n        return sum(self.items)\n\n"
               "def apply_tax(amount):\n    return amount * 1.2\n",
    "dates.py": "def parse_date(text):\n    return text.split('-')\n",
}


def test_chunker_extracts_functions_methods_classes():
    names = {(c["metadata"]["name"], c["metadata"]["chunk_type"]) for c in chunk_file("cart.py", FILES["cart.py"])}
    assert ("Cart", "class") in names and ("Cart.total_price", "method") in names and ("apply_tax", "function") in names


def test_chunker_fallback_for_syntax_errors():
    chunks = chunk_file("bad.py", "def broken(:\n    pass\n" * 30)
    assert chunks and all(c["metadata"]["chunk_type"] == "block" for c in chunks)


def test_index_query_and_no_duplicate_indexing(tmp_path):
    store = CodeVectorStore("repo-1", tmp_path, get_embedder())
    assert store.index(FILES)["status"] == "indexed"
    assert store.index(FILES)["status"] == "up_to_date"          # unchanged code is not re-indexed
    stats = store.stats()
    assert stats["chunks"] >= 4 and stats["files"] == ["cart.py", "dates.py"]
    top = store.query("parse date text split", k=2)
    assert top[0]["name"] == "parse_date" and top[0]["start_line"] == 1 and top[0]["file_path"] == "dates.py"


def test_reindex_when_code_changes_and_clear(tmp_path):
    store = CodeVectorStore("repo-2", tmp_path, get_embedder())
    store.index(FILES)
    changed = {**FILES, "dates.py": FILES["dates.py"] + "\n\ndef other(x):\n    return x\n"}
    assert store.index(changed)["status"] == "indexed"
    store.clear()
    assert store.stats()["chunks"] == 0 and store.query("anything") == []


def test_empty_repo_and_retriever_failure_are_graceful(tmp_path):
    store = CodeVectorStore("repo-3", tmp_path, get_embedder())
    assert store.index({})["status"] == "empty"

    class Broken:
        def query(self, *a, **k):
            raise RuntimeError("boom")
    r = Retriever(Broken())
    assert r.retrieve("x") == [] and r.errors
    assert "no additional" in format_context([])


def test_retriever_excludes_files_and_limits(tmp_path):
    store = CodeVectorStore("repo-4", tmp_path, get_embedder())
    store.index(FILES)
    r = Retriever(store, top_k=1)
    hits = r.retrieve("parse date text split", exclude_files={"dates.py"})
    assert all(h["file_path"] != "dates.py" for h in hits) and len(hits) <= 1
    assert r.log and r.log[0]["query"]
