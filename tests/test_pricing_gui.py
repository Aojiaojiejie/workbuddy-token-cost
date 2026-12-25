"""GUI 侧：手动更新定价按钮、三态金额口径与本地/自付分离展示。"""
from __future__ import annotations

import copy
import json
import os
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


def wait_until(app, pred, timeout: float = 8.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(pred())


def _ts_now() -> int:
    return int(datetime.now(core.CN_TZ).timestamp() * 1000)


def _usage(ts_ms: int, mid: str, model: str = "deepseek-v4.1-flash",
           prompt: int = 1000, hit: int = 800, out: int = 100, credit=None,
           request_model_id: str = "") -> dict:
    raw = {"prompt_tokens": prompt, "prompt_cache_hit_tokens": hit,
           "prompt_cache_miss_tokens": prompt - hit, "completion_tokens": out}
    if credit is not None:
        raw["credit"] = credit
    pd = {"model": model, "messageId": mid, "rawUsage": raw}
    if request_model_id:
        pd["requestModelId"] = request_model_id
    return {"timestamp": ts_ms, "id": mid, "providerData": pd}


def _write(root, sid: str, rows: list[dict]) -> None:
    folder = root / "projects" / "p"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{sid}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")


def _opts(root, offline=True):
    return SimpleNamespace(root=str(root), title="", interval=3600.0, offline=offline,
                           topmost=False, detail="", range="all", since="", until="")


def test_update_pricing_button_manual_only(qapp, tmp_path, monkeypatch):
    # 隔离真实在线价表缓存，避免本机已更新过价表时影响“内置价表”断言
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "no_cache.json"))
    root = tmp_path / "wb"
    now = _ts_now()
    # 取今天某个时刻：命中价按是否高峰由核心层决定，期望值从 core.collect 对齐
    _write(root, "s1", [
        {"type": "ai-title", "content": "Pricing Demo"},
        _usage(now, "m1", prompt=1_000_000, hit=1_000_000, out=0, credit=1.0),
    ])
    win = gui_app.MainWindow(_opts(root, offline=False))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        assert win.price_btn.text() == "更新定价" and win.price_btn.isEnabled()
        assert win.scope.currentText() == "按模型动态计价"
        assert "内置价表" in win.ver_label.text()
        before = win.last_snap.total["cost"]
        assert before > 0

        # 模拟在线拉取：DeepSeek 命中价翻倍（含高峰价同步翻倍）
        new_book = copy.deepcopy(core.BUILTIN_PRICE_BOOK)
        new_book["deepseek-flash"]["hit"] = 0.04
        new_book["deepseek-flash"]["peak"] = {"hit": 0.08, "miss": 2.0, "out": 8.0}
        calls = []

        def fake_refresh(book, cache_path=None, timeout=10.0):
            calls.append(timeout)
            vendors = [{"id": v, "name": n, "ok": True, "count": 1,
                        "error": "", "url": ""} for v, (n, _) in core.VENDOR_SOURCES.items()]
            return {"ok": len(vendors), "failed": 0, "models": len(new_book),
                    "updated_at": time.time(), "vendors": vendors, "book": new_book,
                    "cache_saved": True, "cache_error": ""}

        monkeypatch.setattr(core, "refresh_price_book", fake_refresh)
        win.update_pricing()
        assert win._price_updater is not None
        assert win.price_btn.text() == "更新中…" and not win.price_btn.isEnabled()
        win.update_pricing()          # 进行中不重复启动
        assert wait_until(qapp, lambda: win._price_updater is None)
        assert calls == [10.0]
        assert win.price_btn.text() == "更新定价" and win.price_btn.isEnabled()
        assert win.ctx.price_book["deepseek-flash"]["hit"] == 0.04
        assert "价表更新于" in win.ver_label.text()
        assert "DeepSeek 成功" in win.price_btn.toolTip()
        assert wait_until(qapp, lambda: win.last_snap.total["cost"] > before * 1.5)
        # 表格金额同步刷新
        new_cost = win.last_snap.total["cost"]
        assert win.chart_total.text() == gui_app.fmt_money(win.last_snap.total["cost"])
        assert win.table.item(0, 11).text() == f"{new_cost:.4f}"
    finally:
        win.close()
        qapp.processEvents()


def test_update_pricing_offline_disabled(qapp, tmp_path):
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "Offline"},
                        _usage(_ts_now(), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root, offline=True))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        assert not win.price_btn.isEnabled()
        assert "离线模式" in win.price_btn.toolTip()
        win.update_pricing()
        assert win._price_updater is None
    finally:
        win.close()
        qapp.processEvents()


def test_local_self_api_and_scope_toggle_in_gui(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "qwen4-35b-a3b", "name": "qwen4", "vendor": "Custom",
         "url": "http://127.0.0.1:18180", "apiKey": "local-secret"},
        {"id": "deepseek-flash", "name": "DeepSeek", "vendor": "DeepSeek",
         "url": "https://api.deepseek.com", "apiKey": "sk-secret"},
    ]), encoding="utf-8")
    now = _ts_now()
    _write(root, "platform", [
        {"type": "ai-title", "content": "Platform Job"},
        _usage(now, "p1", model="deepseek-v4.1-flash", prompt=1_000_000, hit=1_000_000,
               out=0, credit=1.0),
    ])
    _write(root, "selfapi", [
        {"type": "ai-title", "content": "Self API Job"},
        _usage(now, "a1", model="deepseek-flash", prompt=1_000_000, hit=0, out=100_000,
               request_model_id="custom-local:deepseek-flash"),
    ])
    _write(root, "localdep", [
        {"type": "ai-title", "content": "Local Job"},
        _usage(now, "l1", model="qwen4-35b-a3b-custom", prompt=1_000_000, hit=0,
               out=100_000, request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    win = gui_app.MainWindow(_opts(root, offline=True))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        rows = {r["sid"]: r for r in win.view_rows}
        assert rows["platform"]["cost"] > 0 and rows["platform"]["cost_wb"] > 0
        assert rows["selfapi"]["cost_api"] > 0 and rows["selfapi"]["cost_wb"] == 0
        assert rows["localdep"]["requests"] == 1 and rows["localdep"]["cost"] == 0
        assert rows["localdep"]["tokens_local"] == 1_100_000
        assert not rows["localdep"]["unpriced"]
        # 平台 + 自付 = 合计
        total = win.last_snap.total
        assert total["cost"] == pytest.approx(total["cost_wb"] + total["cost_api"])
        assert rows["localdep"]["cost_api"] == 0

        # 三态切换：全部调用 → 仅平台 → 自付 API → 全部调用
        assert win.chart_total.text() == gui_app.fmt_money(total["cost"])
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "仅平台"
        assert win.chart_total.text() == gui_app.fmt_money(total["cost_wb"])
        buckets = win.last_snap.daily_by_session
        for sid, vals in win._spark_days().items():
            for day, v in vals:
                assert v == pytest.approx(buckets.get(sid, {}).get(day, {}).get("cost_wb", 0.0))
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "自付 API"
        assert win.chart_total.text() == gui_app.fmt_money(total["cost_api"])
        # 自付口径 Tokens 不含本地部署，不再附带「本地 ¥0」说明；平台/自付分项始终展示
        assert "平台" in win.kpi_cost.sub.toolTip() and "自付" in win.kpi_cost.sub.toolTip()
        assert "本地 ¥0" not in win.kpi_cost.sub.toolTip()
        for sid, vals in win._spark_days().items():
            for day, v in vals:
                assert v == pytest.approx(buckets.get(sid, {}).get(day, {}).get("cost_api", 0.0))
        by_sid = {r["sid"]: r for r in win.view_rows}
        assert by_sid["selfapi"]["cost_api"] == pytest.approx(rows["selfapi"]["cost_api"])
        # 详情窗口跟随口径切换
        win.open_detail(by_sid["selfapi"])
        qapp.processEvents()
        dlg = win.details["selfapi"]
        assert dlg.dscope_btn.text() == "自付 API"
        assert dlg.main_total.text() == gui_app.fmt_money(rows["selfapi"]["cost_api"])
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "全部调用"
        assert dlg.dscope_btn.text() == "全部"
        assert dlg.main_total.text() == gui_app.fmt_money(rows["selfapi"]["cost"])
    finally:
        win.close()
        qapp.processEvents()


def test_unpriced_counts_are_scoped_to_selected_range(qapp, tmp_path):
    """回归：全部调用口径的请求数按当前区间重算，不含区间外未定价请求。"""
    root = tmp_path / "wb"
    now = datetime.now(core.CN_TZ)
    old = now - timedelta(days=10)
    _write(root, "mystery", [
        {"type": "ai-title", "content": "Mystery Job"},
        _usage(int(now.timestamp() * 1000), "m1", credit=1.0),
        _usage(int(old.timestamp() * 1000), "o1", model="unknown-model-x", credit=1.0),
        _usage(int(old.timestamp() * 1000), "o2", model="unknown-model-x", credit=1.0),
        _usage(int(old.timestamp() * 1000), "o3", model="unknown-model-x", credit=1.0),
    ])
    win = gui_app.MainWindow(_opts(root, offline=True))
    try:
        win.range_key = "today"
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("today")
        qapp.processEvents()
        assert win._other_totals(win.rows) == (0, 0)
        assert "未定价" not in win.kpi_req.sub.toolTip()
        assert win.view_rows[0]["requests"] == 1
        win.on_range_changed("30d")
        qapp.processEvents()
        # 全部调用含未定价记录：今天 1 次 + 10 天前 3 次；不再靠「另 N 次未定价」提示拼接口径
        req, tok = win._other_totals(win.rows)
        assert (req, tok) == (0, 0)
        assert win.view_rows[0]["requests"] == 4
        assert "未定价" not in win.kpi_req.sub.toolTip()
        assert "4" in win.kpi_req.value.text()
    finally:
        win.close()
        qapp.processEvents()


def test_non_offline_startup_does_not_fetch_prices(qapp, tmp_path, monkeypatch):
    """启动（非离线、未点按钮）绝不联网拉价。"""
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "no_cache.json"))
    calls = []

    def boom(*args, **kwargs):
        calls.append(1)
        raise AssertionError("启动阶段不应联网拉取定价")

    monkeypatch.setattr(core, "fetch_vendor_prices", boom)
    monkeypatch.setattr(core, "_http_get_text", boom)
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "No Net"},
                        _usage(_ts_now(), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root, offline=False))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        qapp.processEvents()
        assert calls == []
        assert win.price_btn.isEnabled() and win._price_updater is None
    finally:
        win.close()
        qapp.processEvents()


def test_pricing_update_error_and_all_failed_branches(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "no_cache.json"))
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "Err"},
                        _usage(_ts_now(), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root, offline=False))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        before_book = win.ctx.price_book
        win._on_pricing_done({"error": "boom"})
        assert win.price_btn.isEnabled() and win.price_btn.text() == "更新定价"
        assert "定价更新失败" in win.status.text()
        assert win.ctx.price_book is before_book
        failed = {"ok": 0, "failed": 5, "models": 12, "updated_at": time.time(),
                  "vendors": [{"id": v, "name": n, "ok": False, "count": 0,
                               "error": "down", "url": ""}
                              for v, (n, _) in core.VENDOR_SOURCES.items()],
                  "book": before_book, "cache_saved": False, "cache_error": ""}
        win._on_pricing_done(failed)
        assert win.price_btn.isEnabled() and win.price_btn.text() == "更新定价"
        assert "0/5 家成功" in win.status.text()
        assert "已重新计价" not in win.status.text()
        assert win.ctx.price_book is before_book
    finally:
        win.close()
        qapp.processEvents()


def test_close_waits_for_pricing_updater_and_retires_stuck_thread(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "no_cache.json"))
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "Close"},
                        _usage(_ts_now(), "m1", credit=1.0)])

    class DummyUpdater:
        def __init__(self, finishes: bool):
            self.finishes = finishes
            self.waited = None
            self.parent = "unset"

        def isRunning(self):
            return True

        def wait(self, ms):
            self.waited = ms
            return self.finishes

        def setParent(self, parent):
            self.parent = parent

    win = gui_app.MainWindow(_opts(root, offline=False))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        dummy = DummyUpdater(finishes=True)
        win._price_updater = dummy
        win.close()
        qapp.processEvents()
        assert dummy.waited == 25000 and dummy.parent == "unset"
        assert win._price_updater is None
    finally:
        win.deleteLater()
        qapp.processEvents()

    retired = []
    monkeypatch.setattr(gui_app, "_RETIRED_UPDATERS", retired)
    win2 = gui_app.MainWindow(_opts(root, offline=False))
    try:
        assert wait_until(qapp, lambda: win2.last_snap is not None)
        stuck = DummyUpdater(finishes=False)
        win2._price_updater = stuck
        win2.close()
        qapp.processEvents()
        assert stuck.parent is None and retired == [stuck]
        assert win2._price_updater is None
    finally:
        win2.deleteLater()
        qapp.processEvents()
