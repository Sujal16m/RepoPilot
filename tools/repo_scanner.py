"""Safe repository scanning: ZIP extraction, folder inspection, filtering and limits."""
from __future__ import annotations

import fnmatch
import hashlib
import re
import shutil
import stat
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import config


class ScanError(Exception):
    """Raised for problems the user should see (bad ZIP, empty repo, missing folder...)."""


@dataclass
class ScanResult:
    root: Path
    name: str
    files: dict[str, str]                      # relative posix path -> source text
    structure: str = ""
    warnings: list[str] = field(default_factory=list)
    fingerprint: str = ""

    @property
    def file_count(self) -> int:
        return len(self.files)


def is_sensitive(filename: str) -> bool:
    low = filename.lower()
    return any(fnmatch.fnmatch(low, pattern) for pattern in config.SENSITIVE_PATTERNS)


def _ignored_part(parts: tuple[str, ...]) -> bool:
    return any(p in config.IGNORED_DIRS or p.endswith(".egg-info") for p in parts)


def safe_extract_zip(zip_path: Path, dest_root: Path | None = None) -> Path:
    """Extract a ZIP into a fresh folder, guarding against zip-slip, bombs and sensitive files."""
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        raise ScanError(f"ZIP file not found: {zip_path}")
    if zip_path.stat().st_size > config.MAX_ZIP_BYTES:
        raise ScanError("ZIP file is too large (limit "
                        f"{config.MAX_ZIP_BYTES // (1024 * 1024)} MB).")
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise ScanError("The uploaded file is not a valid ZIP archive.") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > config.MAX_ZIP_ENTRIES:
            raise ScanError(f"ZIP contains too many entries (limit {config.MAX_ZIP_ENTRIES}).")
        if sum(i.file_size for i in infos) > config.MAX_UNCOMPRESSED_BYTES:
            raise ScanError("ZIP would expand to more than the allowed size.")

        safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", zip_path.stem) or "project"
        base = Path(dest_root or config.UPLOAD_DIR)
        dest = base / f"{safe_name}_{int(time.time() * 1000)}"
        dest.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest.resolve()

        for info in infos:
            name = info.filename.replace("\\", "/")
            parts = tuple(p for p in name.split("/") if p)
            if not parts:
                continue
            if name.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", name):
                raise ScanError(f"Unsafe path in ZIP rejected: {info.filename}")
            if stat.S_ISLNK(info.external_attr >> 16):
                continue                                   # never create symlinks
            if _ignored_part(parts[:-1] if not info.is_dir() else parts):
                continue
            if info.is_dir():
                continue
            if is_sensitive(parts[-1]):
                continue                                   # never write .env, keys, ...
            target = (dest / Path(*parts)).resolve()
            if dest_resolved not in target.parents:
                raise ScanError(f"Unsafe path in ZIP rejected: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)

    # If the archive contains a single top-level folder, use that as the project root.
    entries = [p for p in dest.iterdir()]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest


def _render_tree(paths: list[str], limit: int = 300) -> str:
    """Render a simple indented tree of relative paths."""
    lines: list[str] = []
    seen_dirs: set[str] = set()
    for rel in sorted(paths)[:limit]:
        parts = rel.split("/")
        for depth in range(len(parts) - 1):
            d = "/".join(parts[: depth + 1])
            if d not in seen_dirs:
                seen_dirs.add(d)
                lines.append("  " * depth + parts[depth] + "/")
        lines.append("  " * (len(parts) - 1) + parts[-1])
    if len(paths) > limit:
        lines.append(f"... and {len(paths) - limit} more files")
    return "\n".join(lines)


def compute_fingerprint(files: dict[str, str]) -> str:
    """Stable hash of all file names + contents; changes whenever the code changes."""
    digest = hashlib.sha256()
    for rel in sorted(files):
        digest.update(rel.encode())
        digest.update(hashlib.sha256(files[rel].encode("utf-8", "replace")).digest())
    return digest.hexdigest()


def scan_repository(root: str | Path) -> ScanResult:
    """Inspect a project folder and return its Python files (without executing anything)."""
    root = Path(root).expanduser()
    if not root.exists() or not root.is_dir():
        raise ScanError(f"Folder not found: {root}")
    root = root.resolve()

    files: dict[str, str] = {}
    all_paths: list[str] = []
    warnings: list[str] = []
    skipped_large = skipped_binary = skipped_sensitive = 0

    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if _ignored_part(rel_parts[:-1]):
            continue
        if is_sensitive(path.name):
            skipped_sensitive += 1
            continue
        rel = "/".join(rel_parts)
        all_paths.append(rel)
        if path.suffix != ".py":
            continue
        if path.stat().st_size > config.MAX_FILE_BYTES:
            skipped_large += 1
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            skipped_binary += 1
            continue
        if len(files) >= config.MAX_PY_FILES:
            warnings.append(f"File limit reached: only the first {config.MAX_PY_FILES} Python files are used.")
            break
        files[rel] = text

    if not files:
        raise ScanError("No Python files were found in this repository.")
    if skipped_large:
        warnings.append(f"{skipped_large} file(s) skipped: larger than {config.MAX_FILE_BYTES // 1000} KB.")
    if skipped_binary:
        warnings.append(f"{skipped_binary} file(s) skipped: not readable as UTF-8 text.")
    if skipped_sensitive:
        warnings.append(f"{skipped_sensitive} sensitive file(s) (e.g. .env, keys) were ignored.")

    return ScanResult(root=root, name=root.name, files=files, structure=_render_tree(all_paths),
                      warnings=warnings, fingerprint=compute_fingerprint(files))
