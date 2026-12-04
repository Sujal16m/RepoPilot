import zipfile

import pytest

from tools.repo_scanner import ScanError, safe_extract_zip, scan_repository


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


def test_scan_filters_ignored_and_sensitive(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x = 1\n")
    (tmp_path / "venv").mkdir()
    (tmp_path / "venv" / "skip.py").write_text("y = 2\n")
    (tmp_path / ".env").write_text("GOOGLE_API_KEY=secret\n")
    (tmp_path / "credentials.py").write_text("TOKEN='abc'\n")
    result = scan_repository(tmp_path)
    assert list(result.files) == ["pkg/a.py"]
    assert "secret" not in str(result.files) and result.file_count == 1
    assert "pkg/" in result.structure


def test_empty_repository_raises(tmp_path):
    (tmp_path / "readme.md").write_text("hi")
    with pytest.raises(ScanError):
        scan_repository(tmp_path)


def test_missing_folder_raises(tmp_path):
    with pytest.raises(ScanError):
        scan_repository(tmp_path / "nope")


def test_invalid_zip(tmp_path):
    bad = tmp_path / "bad.zip"
    bad.write_text("not a zip")
    with pytest.raises(ScanError):
        safe_extract_zip(bad, tmp_path / "out")


def test_zip_slip_rejected(tmp_path):
    z = make_zip(tmp_path / "evil.zip", {"../evil.py": "print(1)"})
    with pytest.raises(ScanError):
        safe_extract_zip(z, tmp_path / "out")


def test_zip_skips_env_and_uses_single_root(tmp_path):
    z = make_zip(tmp_path / "proj.zip", {"proj/main.py": "x = 1\n", "proj/.env": "KEY=1", "proj/.git/config": "x"})
    root = safe_extract_zip(z, tmp_path / "out")
    assert root.name == "proj" and (root / "main.py").exists()
    assert not (root / ".env").exists() and not (root / ".git").exists()
    assert scan_repository(root).file_count == 1
