from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6", reason="GUI dependency is not installed")

import gui_app
import token_cost

ROOT = Path(__file__).resolve().parent.parent


def test_version_has_single_source():
    assert gui_app.VERSION == token_cost.VERSION


def test_version_files_are_synchronized():
    """版本号分布在多处，构建前必须一致（历史只改 VERSION 导致 exe/安装器/ZIP 漂移）。"""
    version = token_cost.VERSION
    parts = [int(p) for p in version.split(".")]
    assert len(parts) in (3, 4)
    padded = (parts + [0, 0, 0, 0])[:4]

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    assert m and m.group(1) == version

    info = (ROOT / "version_info.txt").read_text(encoding="utf-8")
    assert re.search(
        r"filevers=\(\s*" + r",\s*".join(str(x) for x in padded) + r"\s*\)", info)
    assert re.search(
        r"prodvers=\(\s*" + r",\s*".join(str(x) for x in padded) + r"\s*\)", info)
    file_version = ".".join(str(x) for x in parts) if len(parts) == 4 else f"{version}.0"
    assert re.search(
        r"StringStruct\('FileVersion',\s*'" + re.escape(file_version) + r"'\)", info)
    assert re.search(
        r"StringStruct\('ProductVersion',\s*'" + re.escape(file_version) + r"'\)", info)

    # requirements-lock.txt 被 .gitignore 忽略（构建机产物）；全新检出/CI 中可能不存在
    lock_path = ROOT / "requirements-lock.txt"
    if lock_path.is_file():
        lock_head = lock_path.read_text(encoding="utf-8").splitlines()[0]
        lock_match = re.match(r"^# WorkBuddyTokenCost (\S+) - ", lock_head)
        assert lock_match and lock_match.group(1) == version

    installer = (ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert not re.search(r'\$productVersion\s*=\s*"[\d.]+"', installer)
    assert "Cannot determine ProductVersion" in installer


def test_bundled_asset_path_resolves():
    icon = gui_app.resource("assets/app_icon.ico")
    assert icon.is_file()
    assert icon.stat().st_size > 0
