"""测试隔离：账号备注名/头像写入的本地配置目录改到临时目录，避免读到真实用户偏好或污染本机。"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_config_dir(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("wbtc_config")
    monkeypatch.setenv("WORKBUDDY_TOKEN_COST_CONFIG_DIR", str(folder))
    yield folder
