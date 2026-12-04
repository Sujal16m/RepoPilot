"""Build the final report as Markdown and convert it to a simple PDF. API keys are never included."""
from __future__ import annotations

import io
import re
from collections import Counter
from datetime import datetime

from database.history import summarize

SEV_ORDER = ["Critical", "High", "Medium", "Low"]
REPRO = {"reproduced": "Reproduced by test", "not_reproduced": "Not reproduced (unverified)",
         "inconclusive": "Test inconclusive (unverified)", "no_tests": "No test (unverified)"}


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def build_markdown(state: dict) -> str:
    s = summarize(state)
    bugs, fixes = state.get("bugs", []), state.get("fixes", {})
    sev = Counter(b["severity"] for b in bugs)
    out = [f"# RepoPilot Report: {state.get('project_name', 'project')}",
           f"_Generated {datetime.now():%Y-%m-%d %H:%M}_", ""]
    if state.get("errors"):
        out += ["> **Notes / errors during the run**", *[f"> - {e}" for e in state["errors"]], ""]

    out += ["## 1. Repository overview", f"- Python files analysed: **{s['total_files']}**",
            f"- Potential bugs found by AI: **{s['bug_count']}**", f"- Gemini API calls: {state.get('api_calls', 0)}", ""]
    if state.get("structure"):
        out += ["```text", state["structure"][:2500], "```", ""]

    out += ["## 2. Bugs detected", "_Severity distribution:_ " +
            (", ".join(f"{k}: {sev[k]}" for k in SEV_ORDER if sev[k]) or "none"), ""]
    if bugs:
        out += ["| ID | File:Line | Severity | Confidence | Status | Description |", "|---|---|---|---|---|---|"]
        out += [f"| {b['id']} | {_cell(b['file'])}:{b['line']} | {b['severity']} | {b['confidence']} | "
                f"{_cell(b['status'])} | {_cell(b['description'])} |" for b in bugs]
        out.append("")
        for b in bugs:
            out += [f"### {b['id']} - {b['file']}:{b['line']} ({b['severity']})",
                    f"- **Evidence:** {b['evidence']}", f"- **Suggested solution:** {b['suggested_solution']}", ""]

    out += ["## 3. Static analysis results (warnings, not confirmed bugs)"]
    static = state.get("static_findings", [])
    if static:
        out += ["| Tool | File:Line | Code | Message |", "|---|---|---|---|"]
        out += [f"| {f['tool']} | {_cell(f['file'])}:{f['line']} | {f['code']} | {_cell(f['message'])} |"
                for f in static[:60]]
        if len(static) > 60:
            out.append(f"_...and {len(static) - 60} more_")
    else:
        out.append("No static-analysis warnings.")

    rag = state.get("rag_info") or {}
    out += ["", "## 4. RAG retrieval information",
            f"- Index status: {rag.get('status', 'not used')} ({rag.get('chunks', 0)} chunks, "
            f"embedder: {rag.get('embedder', 'n/a')})", f"- Retrieval calls: {len(state.get('retrieval_log', []))}"]
    for r in state.get("retrieval_log", [])[:15]:
        found = ", ".join(f"{x['file_path']}:{x['start_line']}-{x['end_line']}" for x in r["results"]) or "nothing relevant"
        out.append(f"  - {r['purpose']}: {found}")

    out += ["", "## 5. Generated tests"]
    for bid, t in state.get("tests", {}).items():
        out += [f"### {bid}", "```python", t["code"].strip(), "```"]
    if not state.get("tests"):
        out.append("No tests were generated.")

    run = state.get("test_run") or {}
    out += ["", "## 6. Test results",
            f"- Passed: {run.get('passed', 0)}, failed: {run.get('failed', 0)}, errors: {run.get('errors', 0)}"
            + (" (timed out)" if run.get("timed_out") else ""), ""]
    for b in bugs:
        out.append(f"- {b['id']}: {REPRO.get(b.get('repro'), b['status'])}")

    out += ["", "## 7. Proposed fixes"]
    for bid, f in fixes.items():
        out += [f"### {bid} - {f['status']}", f["explanation"] or "(no explanation)", "```diff",
                f.get("diff", "").strip() or "(no diff available)", "```",
                f"- Bug tests pass after fix: {f.get('bug_tests_passed')}; regressions: {len(f.get('regressions', []))}",
                f"- Reviewer notes on risks: {f.get('risks') or 'none given'}", ""]
    if not fixes:
        out.append("No fixes were proposed.")

    applied = [f for f in fixes.values() if f.get("status") == "applied"]
    out += ["## 8. Applied fixes"]
    out += [f"- {f['bug_id']} applied to `{f['file']}` (backup: `{f.get('backup', '?')}`)" for f in applied] or ["None."]
    reg = state.get("regression_run")
    if reg:
        out.append(f"- Regression run after applying: {reg['passed']} passed, {reg['failed']} failed, {reg['errors']} errors")

    remaining = [b for b in bugs if not any(f.get("status") == "applied" and f["bug_id"] == b["id"] for f in fixes.values())]
    out += ["", "## 9. Remaining issues"]
    out += [f"- {b['id']} ({b['severity']}): {b['description']} [{REPRO.get(b.get('repro'), b['status'])}]" for b in remaining] \
        or ["None."]
    out += ["", "---", "_AI-generated analysis. Findings marked unverified are not confirmed bugs._"]
    return "\n".join(out)


def markdown_to_pdf(markdown: str) -> bytes:
    """Very small Markdown -> PDF converter (headings, bullets, code blocks, tables as text)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Preformatted, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    styles = getSampleStyleSheet()
    code_style = ParagraphStyle("code", parent=styles["Code"], fontSize=7, leading=8.5)
    story, in_code = [], False
    for raw in markdown.splitlines():
        if raw.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            story.append(Preformatted(raw[:130], code_style))
            continue
        line = raw.strip()
        if not line:
            story.append(Spacer(1, 4))
        elif line.startswith("#"):
            level = min(len(line) - len(line.lstrip("#")), 3)
            story.append(Paragraph(escape(line.lstrip("# ")), styles[f"Heading{level}"]))
        elif line.startswith("|"):
            if not re.match(r"^\|[-| ]+\|$", line):
                story.append(Preformatted(line.replace("\\|", "/")[:130], code_style))
        else:
            text = escape(re.sub(r"[*_`>]", "", line))
            story.append(Paragraph(("&bull; " + text[2:]) if line.startswith("- ") else text, styles["BodyText"]))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36).build(story)
    return buf.getvalue()
