"""Create, preview and apply small code patches. Originals are always backed up first."""
from __future__ import annotations

import ast
import difflib
import shutil
import time
from pathlib import Path

import config


class PatchError(Exception):
    pass


def apply_snippet(source: str, original: str, fixed: str) -> str:
    """Replace `original` with `fixed` in `source`; the snippet must appear exactly once."""
    if not original.strip():
        raise PatchError("The proposed fix has an empty 'original' snippet.")
    count = source.count(original)
    if count == 0:
        # Tolerate trailing-whitespace differences between the LLM's copy and the file.
        norm = "\n".join(line.rstrip() for line in source.splitlines())
        norm_orig = "\n".join(line.rstrip() for line in original.splitlines())
        if norm_orig and norm.count(norm_orig) == 1:
            return norm.replace(norm_orig, "\n".join(line.rstrip() for line in fixed.splitlines()), 1) \
                + ("\n" if source.endswith("\n") else "")
        raise PatchError("The original snippet was not found in the file.")
    if count > 1:
        raise PatchError("The original snippet matches more than one place in the file.")
    return source.replace(original, fixed, 1)


def validate_python(source: str) -> None:
    try:
        ast.parse(source)
    except SyntaxError as exc:
        raise PatchError(f"The patched file is not valid Python: {exc.msg} (line {exc.lineno})") from exc


def make_diff(original: str, fixed: str, name: str = "file.py") -> str:
    return "".join(difflib.unified_diff(original.splitlines(True), fixed.splitlines(True),
                                        fromfile=f"a/{name}", tofile=f"b/{name}"))


def _safe_target(project_root: Path, rel_path: str) -> Path:
    root = Path(project_root).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents:
        raise PatchError("Refusing to modify a file outside the project folder.")
    return target


def apply_patch(project_root: Path, rel_path: str, new_source: str) -> Path:
    """Write `new_source` to the project file after saving a timestamped backup. Returns the backup path."""
    validate_python(new_source)
    target = _safe_target(project_root, rel_path)
    if not target.is_file():
        raise PatchError(f"File not found: {rel_path}")
    backup = Path(project_root) / config.BACKUP_DIRNAME / time.strftime("%Y%m%d-%H%M%S") / rel_path
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup)
    target.write_text(new_source, encoding="utf-8")
    return backup


def restore_backup(project_root: Path, rel_path: str, backup_path: Path) -> None:
    """Undo a patch by copying the saved original back."""
    target = _safe_target(project_root, rel_path)
    shutil.copy2(backup_path, target)
