"""Central configuration for RepoPilot.

Everything that may need changing (model name, limits, paths) lives here so that
the rest of the code never reads environment variables directly.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# ---- Paths -----------------------------------------------------------------
DATA_DIR = Path(os.getenv("REPOPILOT_DATA_DIR", BASE_DIR / "data"))
CHROMA_DIR = DATA_DIR / "chroma"          # vector database (ChromaDB)
UPLOAD_DIR = DATA_DIR / "uploads"         # extracted ZIP uploads
DB_PATH = DATA_DIR / "history.sqlite3"    # analysis history (SQLite)
REPORTS_DIR = BASE_DIR / "reports"
BACKUP_DIRNAME = ".repopilot_backups"     # originals are saved here before a patch

# ---- Scanner limits ----------------------------------------------------------
MAX_PY_FILES = 200
MAX_FILE_BYTES = 200_000                  # skip bigger Python files
MAX_ZIP_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024
MAX_ZIP_ENTRIES = 5_000

IGNORED_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__", "node_modules",
    ".idea", ".vscode", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox",
    "build", "dist", "site-packages", ".eggs", BACKUP_DIRNAME, "_repopilot_tests",
}
SENSITIVE_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
    "credentials*", "*.secret", "secrets.*", ".npmrc", ".pypirc", ".netrc",
)

# ---- Agent / RAG settings ------------------------------------------------------
EMBEDDING_MODEL = "all-MiniLM-L6-v2"
RAG_TOP_K = 4                    # max chunks passed to an agent
RAG_MAX_CONTEXT_CHARS = 5_000    # hard cap on retrieved context per prompt
RAG_MIN_SIMILARITY = 0.15        # ignore chunks that are barely related
MAX_CHUNK_CHARS = 3_000
MAX_ANALYSIS_PROMPT_CHARS = 14_000   # source text per bug-analysis call
MAX_ANALYSIS_CALLS = 6
MAX_BUGS_TO_TEST = 5             # keeps API usage inside the free tier
MIN_CONFIDENCE = 0.4
MAX_FIX_ATTEMPTS = 2

# ---- Test execution limits -------------------------------------------------------
TEST_TIMEOUT_SECONDS = 60
MAX_OUTPUT_CHARS = 6_000


def get_api_key() -> str | None:
    """Return the Gemini API key from the environment (never hard-coded)."""
    key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not key or key == "your_gemini_api_key":
        return None
    return key


def get_model_name() -> str | None:
    """Return the Gemini model name configured in .env, or None if missing."""
    name = os.getenv("GEMINI_MODEL", "").strip()
    if not name or name == "your_available_gemini_model":
        return None
    return name


def ensure_dirs() -> None:
    for path in (DATA_DIR, CHROMA_DIR, UPLOAD_DIR, REPORTS_DIR):
        path.mkdir(parents=True, exist_ok=True)
