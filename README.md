# 🧭 RepoPilot – AI-Powered Python Repository Debugging Assistant

RepoPilot analyses a Python project, finds *potential* bugs, retrieves related code with RAG, writes pytest tests to
check whether each suspected bug is real, proposes a **minimal fix**, verifies it in a temporary copy and **waits for
your approval** before touching your files.

> ⚠️ **Security notice.** RepoPilot runs generated tests (Python code) from the analysed project. It uses a temporary
> copy, `shell=False`, a timeout, a minimal environment (no API keys) and output limits, but this is **not a security
> sandbox**. Use it only on projects you trust, on your own machine. It is not safe for arbitrary untrusted code or for
> public multi-user deployment.

## 1. Problem statement
Finding the cause of a bug means reading code, guessing, writing a test and trying a fix. LLMs can speed this up, but
they hallucinate: a model saying "this is a bug" proves nothing. RepoPilot separates **claims** from **evidence**:

| Label in the app | Meaning |
|---|---|
| Static analysis warning | Ruff / AST rule fired. A hint, not a bug. |
| Potential bug (AI) | Gemini thinks the code is wrong. **Unverified.** |
| Reproduced by test | A generated test for the *correct* behaviour fails on the current code. |
| Unverified | The test passed, was broken, or could not run. Never called "confirmed". |

## 2. Features
- Upload a ZIP (safe extraction) or choose a local folder; sensitive files (`.env`, keys…) are never read or indexed.
- Static analysis: Python AST checks + Ruff.
- RAG over your code: ChromaDB + local embeddings, function/class-level chunks, persistent index per repository, automatic re-index when code changes.
- Three LangGraph agents: Bug Analyst → Test Generator → Fix & Review.
- Tests run with pytest in a temporary copy of the project.
- Fixes are verified (bug tests pass, no previously passing test now fails), max **2 attempts per bug**.
- Human approval: **Approve and Apply Fix / Reject Fix / Stop workflow**. A backup of the original file is saved first.
- Streamlit UI (Dashboard, Upload, Bug Analysis, RAG Explorer, Test Results, Fix Review, Final Report), SQLite history, Markdown/PDF report.

## 3. Architecture
Exactly three AI agents (`agents/`), coordinated by a LangGraph `StateGraph` (`graph/`), using tools (`tools/`) and RAG (`rag/`).

```mermaid
flowchart TD
    A[1 scan_repo] -->|error / no files| R
    A --> B[2 static_analysis<br/>AST + Ruff]
    B --> C[3 index_code<br/>ChromaDB]
    C --> D[4 bug_analyst<br/>Agent 1]
    D -->|no bugs| R
    D --> E[5 test_generator<br/>Agent 2]
    E --> F[6 run_tests<br/>pytest in temp copy]
    F -->|nothing reproduced| R
    F --> G[7 fix_reviewer<br/>Agent 3]
    G -->|retry, max 2 per bug / next bug| G
    G -->|verified fix exists| H{8 human_approval<br/>graph pauses}
    G -->|none verified| R
    H -->|approve| I[9 apply_fix<br/>backup + patch]
    H -->|reject, more pending| H
    H -->|stop / nothing left| R
    I --> J[10 regression_tests]
    J -->|more pending| H
    J --> R[11 final_report<br/>Markdown + SQLite]
```

The approval step uses LangGraph's `interrupt()` with an in-memory checkpointer: the graph really stops until the UI resumes it.

### RAG workflow
```mermaid
flowchart LR
    U[Python files] --> P[AST parser<br/>functions, methods, classes]
    P -->|syntax error| W[line-window fallback]
    P --> C[chunks + metadata<br/>file, name, start/end line, type]
    W --> C
    C --> E[embeddings<br/>all-MiniLM-L6-v2]
    E --> V[(ChromaDB<br/>one collection per repo)]
    Q[bug description + function names] --> E2[embed query]
    E2 --> V
    V --> T[top-k chunks<br/>similarity filter, size cap,<br/>skip code already in prompt]
    T --> AG[agent prompt]
```

## 4. Technology stack
Python · Gemini API (via LangChain `langchain-google-genai`) · LangGraph · Sentence Transformers `all-MiniLM-L6-v2` ·
ChromaDB · Python AST · Ruff · pytest · Streamlit · SQLite · python-dotenv. Two small helpers not in the original list:
`reportlab` (PDF export) and `pandas` (tables, already a Streamlit dependency).

## 5. Project structure
```
RepoPilot/
├── app.py                  Streamlit UI
├── config.py               paths, limits, model name (read from .env)
├── requirements.txt  .env.example  .gitignore  pytest.ini
├── agents/                 bug_analyst.py  test_generator.py  fix_reviewer.py  llm.py (Gemini client wrapper)
├── graph/                  state.py  nodes.py  routing.py  workflow.py
├── tools/                  repo_scanner.py  static_analysis.py  test_runner.py  patch_manager.py
│                           code_parser.py  report_generator.py
├── rag/                    embeddings.py  code_chunker.py  vector_store.py  retriever.py
├── database/history.py     SQLite history
├── prompts/                bug_analysis.txt  test_generation.txt  fix_review.txt
├── tests/                  unit tests, fake LLM (fakes.py), sample_projects/inventory_app (deliberate bugs)
├── evaluation/             benchmark_cases.py (24 cases)  run_evaluation.py  results/
├── reports/                generated reports
└── data/                   created at runtime: ChromaDB index, uploads, history.sqlite3
```

## 6. Installation on Windows (PowerShell)
Requires Python 3.10+ (tested on Windows with Python 3.13). Keep the project folder **outside OneDrive/Dropbox**: syncing the many temporary files created during test runs makes everything much slower.
```powershell
cd path\to\RepoPilot
py -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
python -m pip install --upgrade pip
pip install -r requirements.txt       # sentence-transformers pulls in PyTorch: this is a large download
```

## 7. Gemini API configuration
1. Create a free key in [Google AI Studio](https://aistudio.google.com/).
2. Create your settings file and edit it:
```powershell
copy .env.example .env
notepad .env
```
```
GOOGLE_API_KEY=your_real_key
GEMINI_MODEL=a_model_name_available_to_your_key
```
Model names change over time, so **there is no model name hard-coded**. If you are unsure, set only the key, start the
app and press **“List models for my key”** in the sidebar, then copy a name into `GEMINI_MODEL` and restart. Prefer a
fast, free-tier model, and avoid specialised models (agent, preview, live, image or embedding models): some only support Google's separate Interactions API and fail with a `400 INVALID_ARGUMENT` error here. The app shows a clear message for a missing key/model, wrong model name, or quota/rate limits.
`.env` is git-ignored and never included in reports.

## 8. Run
```powershell
streamlit run app.py
```
Run the tests (no API key or internet needed): `python -m pytest`

## 9. How RAG and ChromaDB work here
1. **Chunking** – `tools/code_parser.py` uses `ast` to extract functions, methods and classes (plus module-level code). Files that fail to parse are split into overlapping 40-line windows.
2. **Embedding** – each chunk is embedded locally with `all-MiniLM-L6-v2` (downloaded once by sentence-transformers, free). If sentence-transformers or the model is unavailable (e.g. offline first run) RepoPilot falls back to a simple hashing embedder so everything keeps working; the active embedder is shown in the RAG Explorer and in reports. The fallback is much weaker than MiniLM.
3. **Storage** – ChromaDB persists to `data/chroma`, one collection per repository and embedder. A hash of all file contents is stored with the collection: unchanged code is **not** re-indexed, changed code triggers a rebuild. *Rebuild* / *Clear* buttons are in the RAG Explorer.
4. **Retrieval** – queries combine the bug description / static warnings / called function names. Results are filtered by similarity, capped at 4 chunks and ~5,000 characters, and skip code the agent already has in its prompt. If nothing relevant is found, or retrieval fails, the agent simply continues without RAG context.

## 10. Example usage
1. Zip the folder `tests/sample_projects/inventory_app` (keep the ZIP outside the project), then open **Upload Repository** → **Upload ZIP** → *Extract and scan ZIP* → *Start analysis*. Use the ZIP, not the *Local folder* tab: approved fixes are written into whatever folder was scanned, and the tests rely on the sample keeping its deliberate bugs.
2. **Bug Analysis**: select a finding, read evidence and the surrounding code.
3. **Test Results**: see generated tests and whether each bug was *reproduced*.
4. **Fix Review**: compare original/proposed code, check test and regression results, then **Approve and Apply Fix** or **Reject Fix**. Fixes are offered one at a time; after you decide on one, the next appears.
5. **Final Report**: download Markdown or PDF. Past runs are listed on the **Dashboard**.

## 11. Evaluation
```powershell
python -m evaluation.run_evaluation                       # validates the benchmark, runs config 1, and 2+3 if a key is set
python -m evaluation.run_evaluation --limit 5 --sleep 4   # smaller / slower run for free-tier rate limits
```
The benchmark (`evaluation/benchmark_cases.py`) has **24** small modules, each with one known bug (off-by-one, wrong
conditions, wrong return values, division by zero, missing edge cases, bad indexing, logic errors, a mutable default,
3 multi-file cases) plus one correct function as a false-positive trap, ground-truth tests and a reference fix.

Metric definitions: *recall* = cases where a finding lies inside the buggy function ÷ all cases; *precision* = such cases ÷
all findings reported (findings elsewhere count as false positives); reproduction, fix and regression rates are
computed on detected bugs; a fix "succeeds" if the ground-truth bug tests pass on the patched code and a regression is
a ground-truth clean-function test that fails after the patch (proposed fixes are evaluated but not applied).

### Actual results obtained
Benchmark validation and configuration 1 were run on 17 Nov 2026 (`evaluation/results/results.json`, `results.md`):

| Item | Result |
|---|---|
| Benchmark integrity (bug test fails on buggy code, all pass on reference fix) | **24 / 24 valid** |
| Config 1 – Ruff + AST only | 2 findings, 1 of 24 bugs detected → **recall 0.042, precision 0.50**, 0 API calls (only the mutable-default case was caught) |
| Config 2 – Gemini without RAG | **Not run yet** (replace with your results after running with your key) |
| Config 3 – Full RepoPilot with RAG | **Not run yet** |

No Gemini benchmark numbers are claimed. To get them, add your key and run the command above; results are written to
`evaluation/results/`. The unit test `tests/test_evaluation.py` exercises configs 2 and 3 with an oracle fake model to
check the plumbing; those numbers are **not** results. Note that for tiny projects RAG may add little, because most
relevant code already fits in the prompt.

## 12. What was and was not tested
**Automated:** 34 tests pass on Windows (Python 3.13). They cover safe ZIP extraction and the scanner, AST chunking,
ChromaDB indexing/retrieval/re-indexing/clearing, Ruff + AST analysis, the test runner (bug reproduction, timeout, API key
not visible to the child process), patch apply/backup/restore/rejection, SQLite history, Markdown + PDF reports, the whole
LangGraph workflow with a **mocked LLM** (approve, reject, stop, two failed fix attempts, quota error, empty repository,
no-RAG mode), and every Streamlit page including the approve/reject buttons (Streamlit's headless test runner). These
tests use a fake LLM and the lightweight embedder, so they run offline.

**Manual:** the app was run on Windows against the sample project with a real Gemini model and the real
`all-MiniLM-L6-v2` embeddings (visible in the report's RAG section).

**Not tested:** the Gemini benchmark (configs 2 and 3); Linux and macOS; large repositories; public or multi-user
deployment (see the security notice).

## 13. Limitations
- Not a security sandbox (see the notice above). Do not analyse untrusted code.
- AI findings can be wrong; generated tests can be wrong too. A failing generated test is *evidence*, not proof — review it.
- Fixes are only proposed for bugs reproduced by a test, and only verified fixes can be approved. Failed attempts are shown but cannot be applied.
- Fix quality depends on the model; free-tier limits cap the number of files/bugs analysed per run (`config.py`).
- *Local folder* mode edits the folder you point at (after approval, with a backup). Use *Upload ZIP* for demos.
- Only Python projects. Very large files/repos are skipped (limits in `config.py`).
- Workflow state lives in the browser session: closing the tab while a fix awaits approval loses the run (nothing is applied in that case). History is saved when the workflow finishes.
- The PDF export is a plain-text style conversion of the Markdown report.

## 14. Future improvements
Docker-based sandbox for test execution, more languages, project-specific test frameworks, persistent checkpoints so a
paused run survives restarts, richer diff view, one-click undo from the UI, larger benchmark with real-world bugs.
