"""V5.8.1.1 回归：独立审查发现的问题修复验证。"""
from __future__ import annotations

import copy
import csv
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import (  # noqa: E402
    _build_root, _ctx, _opts, _today, _ts, _usage, _write, wait_until,
)
from test_v581 import (  # noqa: E402
    _Pointer, _Wheel, _build_scope_root, _click_chart,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


# ---------------------------------------------------------------- 核心健壮性
def test_malformed_jsonl_and_bad_timestamps_do_not_break_collect(tmp_path):
    root = tmp_path / "wb"
    pdir = root / "projects" / "p"
    pdir.mkdir(parents=True)
    good = _usage(_ts(_today(), 10, 0), "ok1", prompt=1000, hit=200, out=100, credit=1.5)
    lines = [
        json.dumps([1, 2]),
        json.dumps("hello"),
        json.dumps(None),
        json.dumps({"providerData": "oops", "timestamp": 1}),
        json.dumps({"providerData": {"model": "deepseek-flash",
                                     "rawUsage": {"prompt_tokens": "N/A"}}}),
        json.dumps({"providerData": {"model": "deepseek-flash", "rawUsage": {
            "prompt_tokens": 1000, "completion_tokens": 10, "credit": float("nan")}}}),
        json.dumps({**good, "id": "badts", "timestamp": 10 ** 18}),
        json.dumps({**good, "id": "boolts", "timestamp": True}),
        json.dumps({"timestamp": _ts(_today(), 10, 0),
                    "providerData": {"model": "deepseek-flash", "messageId": ["x"],
                                     "rawUsage": {"prompt_tokens": 10,
                                                  "completion_tokens": 1}}}),
        json.dumps(good),
    ]
    (pdir / "mixed.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    snap = core.collect(_ctx(root))
    # 合法记录仍能统计；畸形行被跳过而不是让整次扫描失败
    assert snap.total["requests"] >= 1
    assert snap.total["prompt"] >= 1000
    assert snap.rows and snap.rows[0]["sid"] == "mixed"


def test_parse_record_clamps_negative_miss_and_rejects_nan_credit():
    rec = core.parse_record({"providerData": {
        "model": "deepseek-flash", "messageId": "m1",
        "rawUsage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 5000,
                     "prompt_cache_miss_tokens": 0, "completion_tokens": 10,
                     "credit": float("inf")}}})
    assert rec["prompt"] == 1000 and rec["hit"] == 1000 and rec["miss"] == 0
    assert rec["credit"] is None
    rec2 = core.parse_record({"providerData": {
        "model": "deepseek-flash", "messageId": "m2",
        "rawUsage": {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 400,
                     "prompt_cache_miss_tokens": 600, "completion_tokens": 0}}})
    assert rec2["hit"] == 400 and rec2["miss"] == 600
    msg = core.parse_record({"message": {"usage": {
        "input_tokens": 100, "cache_read_input_tokens": 500, "output_tokens": 5}}})
    assert msg["hit"] == 100 and msg["miss"] == 0 and msg["prompt"] == 100


def test_credit_is_platform_only_and_session_buckets_are_complete(tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root)
    snap = core.collect(_ctx(root))
    total = snap.total
    # 自付 99 / 本地 77 的残留 credit 不得进入任何积分合计（平台 10 + 平台未定价 4）
    assert total["credit"] == 14.0 and total["credit_records"] == 2
    assert total["wb_credit"] == 14.0 and total["api_credit"] == 0.0
    day = next(iter(snap.daily_total.values()))
    assert day["credit"] == 14.0 and day["credit_recs"] == 2
    assert day["tokens_wb"] == 1_650_000 and day["tokens_api"] == 1_140_000
    assert day["tokens_local"] == 232_000
    for days in snap.model_daily_total.values():
        for b in days.values():
            assert b["credit"] == b["wb_credit"]
    # 会话级日/小时桶的 tokens_* 与积分字段不再恒为 0
    for sid, days in snap.daily_by_session.items():
        for day_key, b in days.items():
            assert b["tokens_wb"] + b["tokens_api"] + b["tokens_local"] > 0
            hours = snap.hourly_by_session_day[sid][day_key]
            for field in ("tokens_wb", "tokens_api", "tokens_local",
                          "credit", "credit_recs", "no_credit"):
                assert sum(h.get(field, 0) for h in hours.values()) == pytest.approx(b[field])
    for days in snap.all_daily_by_session.values():
        for b in days.values():
            assert "prompt" in b and "output" in b and "hit" in b


def test_title_filter_without_db_does_not_pollute_aggregates(tmp_path):
    root = tmp_path / "wb"
    _write(root, "keep", [
        {"type": "ai-title", "content": "WANT 任务"},
        _usage(_ts(_today(), 10, 0), "k1", credit=10.0),
    ])
    _write(root, "drop", [
        {"type": "ai-title", "content": "OTHER 任务"},
        _usage(_ts(_today(), 10, 0), "d1", model="glm-5.3-flash", credit=7.0),
    ])
    # 给 drop 配一个子 agent，过滤后也不得出现在子 agent 留档
    subdir = root / "projects" / "p" / "drop" / "subagents"
    subdir.mkdir(parents=True)
    (subdir / "agent-x.jsonl").write_text(
        json.dumps(_usage(_ts(_today(), 11, 0), "s1", model="glm-5.3-flash",
                          credit=3.0)) + "\n", encoding="utf-8")
    ctx = _ctx(root, title="WANT")
    snap = core.collect(ctx)
    assert [r["sid"] for r in snap.rows] == ["keep"]
    assert snap.total["requests"] == 1 and snap.total["credit"] == 10.0
    assert set(snap.daily_total) == {_today().isoformat()}
    assert snap.daily_total[_today().isoformat()]["requests"] == 1
    assert snap.daily_total[_today().isoformat()]["credit"] == 10.0
    assert "drop" not in snap.daily_by_session
    assert set(snap.model_daily_total) == {"deepseek-flash"}
    assert "drop" not in snap.sub_daily and "drop" not in snap.sub_model_daily.get(
        "glm-5.3-flash", {})


def test_price_cache_huge_integer_is_tolerated(tmp_path):
    cache = tmp_path / "cache.json"
    cache.write_text(json.dumps({
        "schema": 1, "updated_at": 1700000000.0,
        "models": {
            "bad-huge": {"vendor": "zhipu", "hit": 10 ** 400, "miss": 1.0, "out": 4.0},
            "bad-peak": {"vendor": "deepseek", "hit": 0.1, "miss": 1.0, "out": 4.0,
                         "peak": {"hit": 10 ** 400, "miss": 2.0, "out": 8.0}},
            "good": {"vendor": "zhipu", "hit": 0.2, "miss": 1.0, "out": 3.0},
        }}), encoding="utf-8")
    book, _src, _price_ts = core.load_price_book(cache_path=cache)
    assert _price_ts > 0
    assert "bad-huge" not in book and "bad-peak" not in book
    assert book["good"]["hit"] == 0.2


def test_refresh_price_book_stale_instance_does_not_overwrite_cache(tmp_path, monkeypatch):
    cache = tmp_path / "pricing_cache.json"
    base = copy.deepcopy(core.BUILTIN_PRICE_BOOK)
    phase = {"v": "deepseek"}

    def fake_fetch(vendor, timeout=10.0):
        if phase["v"] == "deepseek" and vendor == "deepseek":
            return {"deepseek-flash": {"vendor": "deepseek", "hit": 0.03,
                                       "miss": 1.2, "out": 4.8}}
        if phase["v"] == "zhipu" and vendor == "zhipu":
            return {"glm-5.3-flash": {"vendor": "zhipu", "hit": 0.5,
                                      "miss": 1.0, "out": 3.0}}
        raise RuntimeError("not mine")

    monkeypatch.setattr(core, "fetch_vendor_prices", fake_fetch)
    res_a = core.refresh_price_book(copy.deepcopy(base), cache_path=cache, timeout=1.0)
    assert res_a["ok"] == 1 and res_a["cache_saved"]
    # 第二个实例持有更新前读到的旧价表（模拟两窗口同时点更新、B 的请求先发后写）
    phase["v"] = "zhipu"
    res_b = core.refresh_price_book(copy.deepcopy(base), cache_path=cache, timeout=1.0)
    assert res_b["ok"] == 1 and res_b["cache_saved"]
    book, _src, _ts = core.load_price_book(cache_path=cache)
    assert book["deepseek-flash"]["hit"] == 0.03   # A 的成功更新不能被 B 的陈旧快照回滚
    assert book["glm-5.3-flash"]["hit"] == 0.5


def test_cli_rejects_invalid_watch_top_holidays_and_export_failure(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    base = ["token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause"]

    monkeypatch.setattr(sys, "argv", base + ["--watch", "nan"])
    assert core.main() == 2
    assert "不能为负数或非有限值" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", base + ["--top", "-1"])
    assert core.main() == 2
    capsys.readouterr()

    monkeypatch.setattr(sys, "argv", base + ["--holidays", "2026-1-1"])
    assert core.main() == 2
    assert "--holidays" in capsys.readouterr().out

    monkeypatch.setattr(sys, "argv", base + ["--csv", str(tmp_path / "no_dir" / "x.csv")])
    assert core.main() == 2
    out = capsys.readouterr().out
    assert "[错误] CSV 导出失败" in out


# ---------------------------------------------------------------- GUI 回归
def test_detail_all_scope_unpriced_rows_and_credit_and_esc_cleanup(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root, with_old=True)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        rows = {r["sid"]: r for r in win.view_rows}
        assert "platform_unpriced" in rows

        win.open_detail(rows["platform_unpriced"])
        qapp.processEvents()
        dlg = win.details["platform_unpriced"]
        # 全部调用口径：纯未定价任务仍展示真实请求/Token 与「未定价」，而不是 0/0/0.0000
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 1).text() == "1"
        assert dlg.tbl.item(0, 4).text() == gui_app.fmt_tokens(550_000)
        assert dlg.tbl.item(0, 6).text() == "未定价"
        assert dlg.tbl.item(0, 5).text() == "4.0"

        win.open_detail(rows["api_priced"])
        qapp.processEvents()
        dlg_api = win.details["api_priced"]
        # 全部调用口径：自付 API 的残留 credit 不得出现在详情 KPI/逐日明细
        assert "—" in dlg_api.k_credit.value.text()
        assert dlg_api.tbl.item(0, 5).text() == "—"

        # Esc 关闭必须从主窗口字典移除并释放对象
        dlg_api.reject()
        qapp.processEvents()
        assert "api_priced" not in win.details
        assert "platform_unpriced" in win.details
    finally:
        win.close()
        qapp.processEvents()


def test_detail_subagents_all_scope_unpriced_counts(qapp, tmp_path):
    root = tmp_path / "wb"
    today = _today()
    ts = _ts(today, 10, 0)
    _write(root, "parent", [
        {"type": "ai-title", "content": "父会话"},
        _usage(ts, "p1", credit=10.0),
    ])
    subdir = root / "projects" / "p" / "parent" / "subagents"
    subdir.mkdir(parents=True)
    lines = [
        json.dumps({"type": "message", "role": "user",
                    "content": [{"type": "input_text",
                                 "text": '<teammate-message summary="Initial task assignment for subfree">hi</teammate-message>'}]}),
        json.dumps(_usage(ts, "s1", model="hy4.1-flash-free", prompt=300_000,
                          hit=150_000, out=20_000, credit=7.0)),
    ]
    (subdir / "agent-subfree.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        qapp.processEvents()
        row = win.view_rows[0]
        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details["parent"]
        dlg.mode_seg.set_value("agents")
        dlg._on_mode("agents")
        qapp.processEvents()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 2).text() == "1"
        assert dlg.tbl.item(0, 3).text() == gui_app.fmt_tokens(320_000)
        assert dlg.tbl.item(0, 5).text() == "未定价"
        assert "1 次" in dlg.sub_note.text() and "320.0K" in dlg.sub_note.text()
    finally:
        win.close()
        qapp.processEvents()


def test_all_range_subagent_scope_counts_follow_cost_scope(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    today = _today()
    ts = _ts(today, 10, 0)
    (root / "models.json").write_text(json.dumps([
        {"id": "glm-5.3-flash", "url": "https://api.example.com"},
    ]), encoding="utf-8")
    _write(root, "parent", [
        {"type": "ai-title", "content": "平台父会话"},
        _usage(ts, "p1", credit=10.0),
    ])
    subdir = root / "projects" / "p" / "parent" / "subagents"
    subdir.mkdir(parents=True)
    lines = [
        json.dumps({"type": "message", "role": "user",
                    "content": [{"type": "input_text",
                                 "text": '<teammate-message summary="Initial task assignment for subapi">hi</teammate-message>'}]}),
        json.dumps(_usage(ts, "s1", model="glm-5.3-flash", prompt=100_000,
                          hit=50_000, out=10_000, credit=99.0,
                          request_model_id="custom-local:glm-5.3-flash")),
    ]
    (subdir / "agent-subapi.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        qapp.processEvents()
        row_all = win.view_rows[0]
        assert row_all["sub_in_range"] == 1
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "wb"
        row_wb = win.view_rows[0]
        assert row_wb["sub_in_range"] == 0
        assert row_wb["sub_requests"] == 0 and row_wb["sub_cost"] == 0
        assert win.table.item(0, 3).text() == "—"
        assert win._subs_tooltip(row_wb) == "—"
    finally:
        win.close()
        qapp.processEvents()


def test_efficiency_card_respects_model_view_and_table_tooltip_resets(qapp, tmp_path):
    root = tmp_path / "wb"
    today = _today()
    _write(root, "flash_today", [
        {"type": "ai-title", "content": "今日 Flash"},
        _usage(_ts(today, 10, 0), "f1", credit=10.0),
    ])
    _write(root, "glm_old", [
        {"type": "ai-title", "content": "昨日 GLM"},
        _usage(_ts(today - timedelta(days=1), 10, 0), "g1", model="glm-5.3-flash",
               credit=5.0),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("today")
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        # 模型视图聚焦的模型在当前区间无用量：每百积分卡不得借用其它模型的数据
        assert win._efficiency_models() == []
        assert win.kpi_eff.tok.text() == "—" and win.kpi_eff.money.text() == "—"
        assert not win.kpi_eff.model_btn.isEnabled()
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        qapp.processEvents()
        # 口径切换后费用列 tooltip 不得残留旧的「未定价」说明
        _build_scope_root(root / "scope")
        win2 = gui_app.MainWindow(_opts(root / "scope"))
        try:
            assert wait_until(qapp, lambda: win2.last_snap is not None)
            win2.on_range_changed("7d")
            win2.cost_scope = "api"
            win2._refresh_all()
            qapp.processEvents()
            for i in range(win2.table.rowCount()):
                if win2.table.item(i, 11).text() != "未定价":
                    assert win2.table.item(i, 11).toolTip() == ""
            win2.cost_scope = "all"
            win2._refresh_all()
            qapp.processEvents()
            for i in range(win2.table.rowCount()):
                if win2.table.item(i, 11).text() != "未定价":
                    assert win2.table.item(i, 11).toolTip() == ""
            win2.cost_scope = "api"
            win2.metric_seg.set_value("credits")
            win2.on_metric_changed("credits")
            qapp.processEvents()
            assert "自付 API 不消耗积分" in win2.chart._empty
        finally:
            win2.close()
            qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


def test_price_window_zoom_resets_on_range_and_model_switch(qapp, tmp_path):
    root = tmp_path / "wb"
    info = _build_root(root)
    for k in range(3, 32):
        day = info["today"] - timedelta(days=k)
        _write(root, f"history{k}", [
            {"type": "ai-title", "content": f"历史任务{k}"},
            _usage(_ts(day, 12, 0), f"h{k}", "deepseek-v4.1-flash",
                   1_000_000, 500_000, 0, credit=3),
        ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        pw.resize(1440, 920)
        qapp.processEvents()
        chart = pw.main_chart
        x = chart._plot.left() + chart._plot.width() * 0.6
        _click_chart(chart, x)
        d0 = (pw._current_window(pw.snap)[1] - pw._current_window(pw.snap)[0]).days + 1
        chart.wheelEvent(_Wheel(x, 120))
        assert chart._armed and chart.zoom_state() is None
        d1 = (pw._current_window(pw.snap)[1] - pw._current_window(pw.snap)[0]).days + 1
        assert d1 < d0 and pw.range_key == "custom"
        assert chart.parentWidget().property("zoomSelected") is True
        pw._on_range("7d")
        qapp.processEvents()
        assert not chart._armed and chart.zoom_state() is None
        assert chart.parentWidget().property("zoomSelected") is False

        chart2 = pw.credit_chart
        x2 = chart2._plot.left() + chart2._plot.width() * 0.6
        _click_chart(chart2, x2)
        chart2.wheelEvent(_Wheel(x2, 120))
        assert chart2._armed and chart2.zoom_state() is None
        d2 = (pw._current_window(pw.snap)[1] - pw._current_window(pw.snap)[0]).days + 1
        assert d2 < 7 and pw.range_key == "custom"
        target = next(m for m in pw._eligible)
        pw._select_model(target)
        qapp.processEvents()
        assert not chart2._armed and chart2.zoom_state() is None
        pw.reject()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


def test_chart_drag_does_not_disarm_and_small_point_sets_ignore_zoom(qapp):
    n = 24
    points = [{"label": f"12/{i + 1:02d}", "tip": f"2026-12-{i + 1:02d}",
               "value": float(i % 5 + 1)} for i in range(n)]
    chart = gui_app.TimeSeriesChart(gui_app.VIOLET, "bar", zoomable=True)
    chart.resize(480, 160)
    chart.set_data(points)
    chart.grab()
    mid = chart._plot.center().x()
    _click_chart(chart, mid)
    assert chart._armed and chart.zoom_state() is None
    # 未缩放时按住拖动超过点击容差也不应取消选中
    p0 = chart._plot.left() + chart._plot.width() * 0.5
    chart.mousePressEvent(_Pointer(p0))
    chart.mouseMoveEvent(_Pointer(p0 + 30, buttons=Qt.LeftButton))
    chart.mouseReleaseEvent(_Pointer(p0 + 30, buttons=0))
    assert chart._armed
    # 缩放后真实点击（含 1-3px 手抖）仍在容差内，按点击处理：取消选中并恢复全量
    chart.wheelEvent(_Wheel(mid, 120))
    assert chart.zoom_state() is not None
    p0 = chart._plot.center().x()
    chart.mousePressEvent(_Pointer(p0))
    chart.mouseMoveEvent(_Pointer(p0 + 2, buttons=Qt.LeftButton))
    chart.mouseReleaseEvent(_Pointer(p0 + 2, buttons=0))
    assert not chart._armed and chart.zoom_state() is None
    # 缩放后拖动超过容差是平移，不取消选中
    _click_chart(chart, mid)
    chart.wheelEvent(_Wheel(mid, 120))
    assert chart._armed and chart.zoom_state() is not None
    p0 = chart._plot.center().x()
    chart.mousePressEvent(_Pointer(p0))
    chart.mouseMoveEvent(_Pointer(p0 + 30, buttons=Qt.LeftButton))
    chart.mouseReleaseEvent(_Pointer(p0 + 30, buttons=0))
    assert chart._armed and chart.zoom_state() is not None

    multi = gui_app.MultiLineChart()
    multi.resize(720, 260)
    multi.set_data([p["label"] for p in points], [p["tip"] for p in points],
                   [{"name": "flash", "color": gui_app.BLUE,
                     "values": [p["value"] for p in points]}])
    multi.grab()
    mid = multi._plot.center().x()
    _click_chart(multi, mid)
    p0 = multi._plot.left() + multi._plot.width() * 0.5
    multi.mousePressEvent(_Pointer(p0))
    multi.mouseMoveEvent(_Pointer(p0 + 30, buttons=Qt.LeftButton))
    multi.mouseReleaseEvent(_Pointer(p0 + 30, buttons=0))
    assert multi._armed

    small_points = points[:5]
    small = gui_app.TimeSeriesChart(gui_app.VIOLET, "bar", zoomable=True)
    small.resize(480, 160)
    small.set_data(small_points)
    small.grab()
    x = small._plot.center().x()
    _click_chart(small, x)
    w = _Wheel(x, 120)
    small.wheelEvent(w)
    assert not small._armed and w.accepted is False and small.zoom_state() is None

    small_multi = gui_app.MultiLineChart()
    small_multi.resize(720, 260)
    small_multi.set_data([p["label"] for p in small_points],
                         [p["tip"] for p in small_points],
                         [{"name": "flash", "color": gui_app.BLUE,
                           "values": [p["value"] for p in small_points]}])
    small_multi.grab()
    x = small_multi._plot.center().x()
    ev = _Pointer(x)
    small_multi.mousePressEvent(ev)
    w = _Wheel(x, 120)
    small_multi.wheelEvent(w)
    assert ev.accepted is False
    assert not small_multi._armed and w.accepted is False and small_multi.zoom_state() is None


def test_async_export_uses_worker_and_writes_file(qapp, tmp_path):
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "导出任务"},
                        _usage(_ts(_today(), 10, 0), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        out = tmp_path / "async_export.json"
        worker = win.export_async("json", str(out))
        assert worker is not None
        assert wait_until(qapp, lambda: out.exists() and "已导出" in win.status.text(),
                          timeout=8.0)
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["version"] == core.VERSION
        assert payload["total"]["requests"] == 1
        assert wait_until(qapp, lambda: not win._task_workers, timeout=5.0)
    finally:
        win.close()
        qapp.processEvents()


def test_elided_label_text_and_close_waits_for_running_scanner(qapp, tmp_path, monkeypatch):
    lab = gui_app.ElidedLabel("old")
    lab.setText("new title")
    assert lab.text() == "new title"

    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "Close"},
                        _usage(_ts(_today(), 10, 0), "m1", credit=1.0)])
    real_collect = core.collect
    started = {"v": False}

    def slow_collect(ctx):
        if not started["v"]:
            started["v"] = True
            time.sleep(1.8)
        return real_collect(ctx)

    monkeypatch.setattr(core, "collect", slow_collect)
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="all", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        assert wait_until(qapp, lambda: started["v"], timeout=3.0)
        t0 = time.monotonic()
        win.close()
        elapsed = time.monotonic() - t0
        qapp.processEvents()
        assert not win.scanner.isRunning()
        assert elapsed >= 0.5
    finally:
        win.deleteLater()
        qapp.processEvents()


def test_load_active_ids_tolerates_malformed_session_files(tmp_path):
    d = tmp_path / "sessions"
    d.mkdir()
    (d / "null.json").write_text("null", encoding="utf-8")
    (d / "list.json").write_text("[]", encoding="utf-8")
    (d / "num.json").write_text("123", encoding="utf-8")
    (d / "badid.json").write_text(json.dumps(
        {"kind": "interactive", "sessionId": ["x"]}), encoding="utf-8")
    (d / "empty.json").write_text(json.dumps(
        {"kind": "interactive", "sessionId": ""}), encoding="utf-8")
    (d / "other.json").write_text(json.dumps(
        {"kind": "background", "sessionId": "keep-out"}), encoding="utf-8")
    (d / "ok.json").write_text(json.dumps(
        {"kind": "interactive", "sessionId": "keep-in"}), encoding="utf-8")
    assert core.load_active_ids(d) == {"keep-in"}


def test_cli_watch_export_failure_prints_and_returns_nonzero(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "实时导出"},
                        _usage(_ts(_today(), 10, 0), "m1", credit=1.0)])
    argv = ["token_cost.py", "--root", str(root), "--watch", "1", "--count", "1",
            "--offline", "--no-pause", "--csv", str(tmp_path / "no_dir" / "x.csv")]
    monkeypatch.setattr(sys, "argv", argv)
    rc = core.main()
    captured = capsys.readouterr()
    assert rc == 2
    assert "[错误] CSV 导出失败" in captured.err


def test_scanner_and_interval_coerce_non_numeric_and_invalid(qapp, monkeypatch, capsys):
    assert gui_app._coerce_interval(None) == 3.0
    assert gui_app._coerce_interval("abc") == 3.0
    assert gui_app._coerce_interval(float("nan")) == 3.0
    assert gui_app._coerce_interval(0) == 3.0
    assert gui_app._coerce_interval(-2) == 3.0
    assert gui_app._coerce_interval(0.01) == 3.0
    assert gui_app._coerce_interval(5) == 5.0
    assert gui_app._coerce_interval(1e308) == 86400.0
    scanner = gui_app.Scanner(None, None)
    try:
        assert scanner.interval == 3.0
    finally:
        scanner.deleteLater()
    scanner2 = gui_app.Scanner(None, "7")
    try:
        assert scanner2.interval == 7.0
    finally:
        scanner2.deleteLater()
    monkeypatch.setattr(sys, "argv", ["gui_app.py", "--interval", "0.01"])
    assert gui_app.main() == 2
    assert "不小于 0.1" in capsys.readouterr().out


def test_price_window_request_sum_uses_platform_requests(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        pw.resize(1200, 800)
        qapp.processEvents()
        pw._refresh()
        qapp.processEvents()
        # 平台口径 2 次（平台已定价 + 平台未定价），不含自付 2 次与本地 1 次
        assert "请求 2 次" in pw.k_sum.sub.toolTip()
        assert "积分 14.0" in pw.k_sum.sub.toolTip()
        pw.reject()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


def test_pricing_done_after_close_does_not_start_task(qapp, tmp_path):
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "关闭回归"},
                        _usage(_ts(_today(), 10, 0), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        started = []
        win._start_task = lambda *a, **k: started.append(a)
        win.close()
        qapp.processEvents()
        win._on_pricing_done({"ok": 1, "book": {}, "models": 1,
                              "updated_at": time.time(), "vendors": [],
                              "cache_saved": True})
        assert started == []
        assert win._task_workers == []
    finally:
        win.deleteLater()
        qapp.processEvents()


def test_task_worker_runs_callback_and_is_released_after_finished(qapp, tmp_path):
    root = tmp_path / "wb"
    _write(root, "s1", [{"type": "ai-title", "content": "任务线程"},
                        _usage(_ts(_today(), 10, 0), "m1", credit=1.0)])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        got = []
        worker = win._start_task(lambda: 42, got.append, "测试任务")
        assert worker is not None and worker in win._task_workers
        assert wait_until(qapp, lambda: got == [42] and not win._task_workers,
                          timeout=5.0)
        qapp.processEvents()
        # 关闭时若任务仍在运行，closeEvent 等待线程结束并清空跟踪，不调用回调
        got2 = []
        started = {"v": False}

        def slow():
            started["v"] = True
            time.sleep(0.6)
            return "late"

        win._start_task(slow, got2.append, "慢任务")
        assert wait_until(qapp, lambda: started["v"], timeout=3.0)
        win.close()
        qapp.processEvents()
        assert win._task_workers == []
        assert got2 == []
    finally:
        win.deleteLater()
        qapp.processEvents()


def test_detail_chip_tooltip_refreshes_when_scope_changes_tokens(qapp, tmp_path):
    root = tmp_path / "wb"
    ts = _ts(_today(), 10, 0)
    _write(root, "mixed", [
        {"type": "ai-title", "content": "混合未定价"},
        _usage(ts, "p1", model="hy4.1-flash-free", prompt=500_000, hit=400_000,
               out=50_000, credit=4.0),
        _usage(ts, "a1", model="hy4.1-flash-free", prompt=300_000, hit=250_000,
               out=20_000, credit=7.0,
               request_model_id="custom-local:hy4.1-flash-free"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["mixed"]

        def chip_tip() -> str:
            tips = []
            for i in range(dlg.chip_layout.count()):
                w = dlg.chip_layout.itemAt(i).widget()
                if w is not None and hasattr(w, "toolTip"):
                    tips.append(w.toolTip())
            return "\n".join(tips)

        win.cost_scope = "wb"
        win.scope_btn.setText(gui_app.SCOPE_LABELS["wb"])
        win._refresh_all()
        qapp.processEvents()
        dlg._refresh()
        qapp.processEvents()
        assert gui_app.fmt_tokens(550_000) in chip_tip()
        win.cost_scope = "api"
        win.scope_btn.setText(gui_app.SCOPE_LABELS["api"])
        win._refresh_all()
        qapp.processEvents()
        dlg._refresh()
        qapp.processEvents()
        tip_api = chip_tip()
        assert gui_app.fmt_tokens(320_000) in tip_api
        assert gui_app.fmt_tokens(550_000) not in tip_api
    finally:
        win.close()
        qapp.processEvents()


def test_no_credit_is_platform_only_for_self_api_and_local(tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    ts = _ts(_today(), 10, 0)
    (root / "models.json").write_text(json.dumps([
        {"id": "glm-5.3-flash", "url": "https://api.example.com"},
        {"id": "qwen4-35b-a3b", "url": "http://127.0.0.1:1234"},
    ]), encoding="utf-8")
    _write(root, "api_only", [_usage(ts, "a1", model="glm-5.3-flash",
                                     request_model_id="custom-local:glm-5.3-flash")])
    _write(root, "local_only", [_usage(ts, "l1", model="qwen4-35b-a3b-custom",
                                       request_model_id="custom-local:qwen4-35b-a3b")])
    _write(root, "platform_missing", [_usage(ts, "p1")])
    snap = core.collect(_ctx(root))
    # 自付/本地无 credit 不算“平台缺失积分”；只有平台那条计入
    assert snap.total["no_credit_records"] == 1
    assert snap.daily_total[_today().isoformat()]["no_credit"] == 1
    for model in ("glm-5.3-flash", "qwen4-35b-a3b"):
        for b in snap.model_daily_total[model].values():
            assert b["no_credit"] == 0
    for sid in ("api_only", "local_only"):
        for b in snap.daily_by_session[sid].values():
            assert b["no_credit"] == 0


def test_all_scope_includes_unpriced_usage_in_kpi_table_and_detail(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.cost_scope == "all"
        rows = {r["sid"]: r for r in win.view_rows}
        assert rows["platform_unpriced"]["requests"] == 1
        assert rows["platform_unpriced"]["total"] == 550_000
        assert rows["platform_unpriced"]["hit"] == 100_000
        assert rows["api_unpriced"]["requests"] == 1
        assert rows["api_unpriced"]["total"] == 320_000
        # 全部调用含 5 条记录（平台/自付/本地/未定价）；不再另计「另 N 次未定价」
        assert ">5</span>" in win.kpi_req.value.text()
        assert gui_app.fmt_tokens(3_022_000) in win.kpi_tokens.value.text()
        assert "另" not in win.kpi_req.sub.toolTip()
        idx = next(i for i in range(win.table.rowCount())
                   if win.table.item(i, 1).text() == "平台未定价任务")
        assert win.table.item(idx, 5).text() == "1"
        assert win.table.item(idx, 9).text() == gui_app.fmt_tokens(550_000)
        assert win.table.item(idx, 7).text() == "20.00%"
        assert win.table.item(idx, 11).text() == "未定价"

        win.open_detail(rows["platform_unpriced"])
        qapp.processEvents()
        dlg = win.details["platform_unpriced"]
        assert "1" in dlg.k_req.value.text()
        assert gui_app.fmt_tokens(550_000) in dlg.k_tokens.value.text()
        assert dlg.main_total.text() == "¥0.00"
        assert "未定价模型" in dlg.main_chart._empty
        assert sum(p["value"] for p in dlg.req_chart._points) == 1
        assert dlg.tbl.item(0, 1).text() == "1"
        assert dlg.tbl.item(0, 4).text() == gui_app.fmt_tokens(550_000)
        assert dlg.tbl.item(0, 6).text() == "未定价"

        win.open_detail(rows["api_unpriced"])
        qapp.processEvents()
        dlg2 = win.details["api_unpriced"]
        assert "1" in dlg2.k_req.value.text()
        assert gui_app.fmt_tokens(320_000) in dlg2.k_tokens.value.text()
        assert dlg2.tbl.item(0, 5).text() == "—"
        assert dlg2.tbl.item(0, 6).text() == "未定价"
    finally:
        win.close()
        qapp.processEvents()


def test_empty_or_zero_charts_cannot_arm_zoom(qapp):
    n = 12
    zero_points = [{"label": f"12/{i + 1:02d}", "tip": f"2026-12-{i + 1:02d}",
                    "value": 0.0} for i in range(n)]
    chart = gui_app.TimeSeriesChart(gui_app.VIOLET, "bar", zoomable=True)
    chart.resize(480, 160)
    chart.set_data(zero_points)
    chart.grab()
    _click_chart(chart, 120)
    assert not chart._armed and chart.zoom_state() is None
    w = _Wheel(120, 120)
    chart.wheelEvent(w)
    assert w.accepted is False

    labels = [p["label"] for p in zero_points]
    tips = [p["tip"] for p in zero_points]
    multi = gui_app.MultiLineChart()
    multi.resize(720, 260)
    multi.set_data(labels, tips, [{"name": "flash", "color": gui_app.BLUE,
                                   "values": [None] * n}])
    multi.grab()
    ev = _Pointer(240)
    multi.mousePressEvent(ev)
    assert not ev.accepted and not multi._armed and multi.zoom_state() is None
    w2 = _Wheel(240, 120)
    multi.wheelEvent(w2)
    assert w2.accepted is False

    # tips 短于 labels 时补齐，缩放到尾部不越界
    multi.set_data(labels, tips[:2], [{"name": "flash", "color": gui_app.BLUE,
                                       "values": [float(i + 1) for i in range(n)]}])
    multi.grab()
    _click_chart(multi, multi._plot.center().x())
    assert multi._armed
    multi.zoom_at(multi._plot.right(), 5.0)
    multi.set_data(labels, tips[:2], [{"name": "flash", "color": gui_app.BLUE,
                                       "values": [float(i + 1) for i in range(n)]}])
    multi.grab()
    lo, hi = multi.visible_range()
    assert 0 <= lo <= hi < n


def test_token_price_bounds_bool_and_csv_formula_guard(tmp_path):
    bad_prompt = {"providerData": {"model": "deepseek-flash", "rawUsage": {
        "prompt_tokens": 10 ** 400, "completion_tokens": 1}}}
    bad_out = {"providerData": {"model": "deepseek-flash", "rawUsage": {
        "prompt_tokens": 10, "completion_tokens": 10 ** 400}}}
    assert core.parse_record(bad_prompt) is None
    assert core.parse_record(bad_out) is None
    for bad in (True, 10 ** 9):
        with pytest.raises(ValueError):
            core._num(bad)
    cache = tmp_path / "c.json"
    cache.write_text(json.dumps({
        "schema": 1, "updated_at": 1700000000.0,
        "models": {
            "bad": {"vendor": "zhipu", "hit": 1e300, "miss": 1.0, "out": 3.0},
            "ok": {"vendor": "zhipu", "hit": 0.1, "miss": 1.0, "out": 3.0},
        }}), encoding="utf-8")
    book, _src, _price_ts = core.load_price_book(cache_path=cache)
    assert "bad" not in book and "ok" in book

    root = tmp_path / "wb"
    _write(root, "evil", [
        {"type": "ai-title", "content": "=HYPERLINK(\"http://x\")"},
        _usage(_ts(_today(), 10, 0), "e1", credit=1.0),
    ])
    # 会话 ID 来自文件名，与标题同处不受信任的输入域，同样需要公式前缀防护
    _write(root, "=1+1", [
        {"type": "ai-title", "content": "普通标题"},
        _usage(_ts(_today(), 10, 0), "e2", credit=1.0),
    ])
    ctx = _ctx(root)
    out = tmp_path / "o.csv"
    ctx.args.csv = str(out)
    snap = core.collect(ctx)
    core.export_files(ctx, snap, quiet=True)
    rows = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8-sig"))))
    by_title = {r[1]: r for r in rows[1:]}
    assert by_title["'=HYPERLINK(\"http://x\")"][0] == "evil"
    assert by_title["普通标题"][0] == "'=1+1"


def test_model_filter_unpriced_model_buckets_match_daily(tmp_path):
    root = tmp_path / "wb"
    _write(root, "s1", [
        _usage(_ts(_today(), 10, 0), "u1", model="hy4.1-flash-free",
               prompt=500_000, hit=100_000, out=50_000, credit=4.0),
    ])
    snap = core.collect(_ctx(root, model_filter="hy4.1-flash"))
    day = _today().isoformat()
    d = snap.daily_total[day]
    m = snap.model_daily_total["hy4.1-flash"][day]
    for key in ("requests", "prompt", "hit", "miss", "output", "total",
                "peak", "offpeak", "all_requests", "all_tokens", "all_prompt",
                "all_hit", "all_miss", "all_output", "all_peak", "all_offpeak"):
        assert m[key] == d[key], key
    assert m["requests"] == 1 and m["all_requests"] == 1


def test_unpriced_subagent_tooltip_and_defensive_snapshots(qapp, tmp_path):
    root = tmp_path / "wb"
    ts = _ts(_today(), 10, 0)
    _write(root, "parent", [
        {"type": "ai-title", "content": "父会话"},
        _usage(ts, "p1", model="hy4.1-flash-free", prompt=300_000, hit=100_000,
               out=20_000, credit=4.0),
    ])
    subdir = root / "projects" / "p" / "parent" / "subagents"
    subdir.mkdir(parents=True)
    (subdir / "agent-free.jsonl").write_text(
        json.dumps(_usage(ts, "s1", model="hy4.1-flash-free", prompt=200_000,
                          hit=50_000, out=10_000, credit=1.0)) + "\n",
        encoding="utf-8")
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        qapp.processEvents()
        row = win.view_rows[0]
        tip = win._subs_tooltip(row)
        assert "未定价" in tip and "0.0000" not in tip

        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details["parent"]
        dlg.set_snapshot(None)  # 防御：不抛异常
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        pw.set_snapshot(None)
        pw.reject()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- R4 复审遗留修复
def test_credit_record_bound_and_nonfinite_division_guards(tmp_path, capsys):
    bad = core.parse_record({"providerData": {
        "model": "deepseek-flash", "messageId": "x",
        "rawUsage": {"prompt_tokens": 100, "completion_tokens": 10, "credit": 1e308}}})
    # 超上限按「缺 credit」处理：用量保留，只是不信任这条积分值
    assert bad is not None and bad["prompt"] == 100 and bad["credit"] is None
    for value, expected in ((core.MAX_CREDIT_PER_RECORD, core.MAX_CREDIT_PER_RECORD),
                            (core.MAX_CREDIT_PER_RECORD + 1, None),
                            (-1.0, None), (True, None), (10 ** 400, None)):
        rec = core.parse_record({"providerData": {
            "model": "deepseek-flash", "messageId": "y",
            "rawUsage": {"prompt_tokens": 100, "completion_tokens": 10, "credit": value}}})
        assert rec["credit"] == expected, value

    # 次正规数分母把除法推成 inf；NaN/inf 输入同样不得当成有效折算
    assert core.credit_value_per_100({"credit": 5e-324, "cost_wb": 1.0}) is None
    assert core.credit_value_per_100({"credit": float("inf"), "cost_wb": 1.0}) is None
    assert core.credit_value_per_100({"credit": 10.0, "cost_wb": float("nan")}) is None
    assert core.credit_value_per_100({"credit": 10.0, "cost_wb": 3.0}) == pytest.approx(30.0)
    assert gui_app.per_100_credit(1.0, 5e-324) is None
    assert gui_app.per_100_credit(1.0, 0.0) is None
    assert gui_app.per_100_credit(float("nan"), 10.0) is None
    assert gui_app.per_100_credit(3.0, 10.0) == pytest.approx(30.0)

    root = tmp_path / "wb"
    _write(root, "huge", [
        _usage(_ts(_today(), 10, 0), "h1", credit=1e308),
        _usage(_ts(_today(), 10, 0), "h2", credit=1e308),
    ])
    ctx = _ctx(root)
    out_json, out_csv = tmp_path / "o.json", tmp_path / "o.csv"
    ctx.args.json, ctx.args.csv = str(out_json), str(out_csv)
    snap = core.collect(ctx)
    assert snap.total["requests"] == 2
    assert math.isfinite(snap.total["credit"]) and snap.total["credit"] == 0.0
    assert snap.total["credit_records"] == 0 and snap.total["no_credit_records"] == 2
    report = core.build_report(ctx, snap)
    assert not re.search(r"\binf\b|\bnan\b", report, re.I)
    core.export_files(ctx, snap, quiet=True)
    raw = out_json.read_text(encoding="utf-8")
    assert "Infinity" not in raw and "NaN" not in raw
    json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    assert not re.search(r"\binf\b|\bnan\b", out_csv.read_text(encoding="utf-8-sig"), re.I)
    capsys.readouterr()


def test_gui_efficiency_card_avoids_inf_with_subnormal_credit(qapp, tmp_path):
    root = tmp_path / "wb"
    _write(root, "tiny", [
        {"type": "ai-title", "content": "微小积分任务"},
        _usage(_ts(_today(), 10, 0), "t1", "deepseek-v4.1-flash", 1_000_000, 0, 100_000,
               credit=5e-324),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.last_snap.total["credit"] == 5e-324
        # 每百积分除法溢出时按「无法折算」显示 —，不得出现 inf
        assert win.kpi_eff.tok.text() == "—"
        assert win.kpi_eff.money.text() == "—"
        blob = (win.kpi_eff.tok.text() + win.kpi_eff.money.text() + win.kpi_eff.toolTip()).lower()
        assert "inf" not in blob and "nan" not in blob
        # 价格变化窗口：日折算、区间平均、模型对比同样不得出现 inf
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        assert all(v is None for s in pw.main_chart._series for v in s["values"])
        assert pw.hero_value.text() == "—"
        assert "—" in pw.k_avg.value.text()
        assert pw.rank._rows == []
        blob2 = (pw.hero_value.text() + pw.k_sum.value.text()
                 + pw.k_avg.value.text() + pw.k_avg.sub.toolTip()).lower()
        assert "inf" not in blob2 and "nan" not in blob2
        pw.close()
    finally:
        win.close()
        qapp.processEvents()


def test_watch_interval_bounds_and_sleep_overflow_fallback(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    base = ["token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause"]
    for bad in ("1e10", "86401", "0.000001", "0.05"):
        monkeypatch.setattr(sys, "argv", base + ["--watch", bad])
        assert core.main() == 2
        assert "--watch 需在 0.1 ~ 86400 秒之间" in capsys.readouterr().out
    for bad in ("nan", "inf"):
        monkeypatch.setattr(sys, "argv", base + ["--watch", bad])
        assert core.main() == 2
        assert "不能为负数或非有限值" in capsys.readouterr().out
    # 实时模式（非 --once）同样在进入循环前拦截超大间隔
    monkeypatch.setattr(sys, "argv", ["token_cost.py", "--root", str(root), "--offline",
                                      "--no-pause", "--watch", "1e10", "--count", "1"])
    assert core.main() == 2
    capsys.readouterr()
    for good in ("0.1", "86400", "0"):
        monkeypatch.setattr(sys, "argv", base + ["--watch", good])
        assert core.main() == 0
        capsys.readouterr()

    # 直接调用 watch_loop 收到 time_t 装不下的间隔或 NaN：经可替换休眠入口退化为默认 3 秒，不抛异常
    ctx = _ctx(root)
    ctx.args.count, ctx.args.no_pause = 2, True
    ctx.args.csv = ctx.args.json = ""
    for bad_interval, exc in ((1e10, OverflowError("timestamp out of range")),
                              (float("nan"), ValueError("Invalid value NaN"))):
        calls = []

        def fake_sleep(sec, _exc=exc, _calls=calls):
            _calls.append(sec)
            if len(_calls) == 1:
                raise _exc
        # 只替换 core 的休眠入口，不动全局 time.sleep，避免影响其他线程/框架
        monkeypatch.setattr(core, "_SLEEP", fake_sleep)
        assert core.watch_loop(ctx, bad_interval) == 0
        assert len(calls) == 2 and calls[1] == 3.0
        capsys.readouterr()


def test_cli_dates_require_yyyy_mm_dd(tmp_path, monkeypatch, capsys):
    assert core.parse_date_bounds("2026-12-25", "2026-12-31") == (
        date(2026, 12, 25), date(2026, 12, 31))
    assert core.parse_holidays("2026-10-01, 2026-10-02") == {"2026-10-01", "2026-10-02"}
    for bad in ("20261225", "2026-W52-5", "2026-1-1", "2026/12/25",
                "2026-02-30", "2026-13-01", "2026-12-25T00:00", " 2026-12-25"):
        with pytest.raises(ValueError, match="--since"):
            core.parse_date_bounds(bad, "")
        with pytest.raises(ValueError, match="--until"):
            core.parse_date_bounds("", bad)
    for bad in ("20261225", "2026-W52-5", "2026-1-1", "2026/12/25",
                "2026-02-30", "2026-13-01", "2026-12-25T00:00"):
        with pytest.raises(ValueError, match="--holidays"):
            core.parse_holidays(bad)
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    cli = ["token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause"]
    for tail, needle in (
            (["--since", "20261225"], "--since 需为 YYYY-MM-DD 格式"),
            (["--since", "2026-02-30"], "--since 需为 YYYY-MM-DD 格式"),
            (["--holidays", "2026-02-30"], "--holidays 日期格式错误")):
        monkeypatch.setattr(sys, "argv", cli + tail)
        assert core.main() == 2
        assert needle in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", cli + ["--holidays", "2026-10-01,2026-10-02"])
    assert core.main() == 0
    capsys.readouterr()
    # GUI 入口共用同一解析函数；用独立子进程 + 超时验证，校验若回归也不会挂死测试套件
    gui_py = Path(gui_app.__file__).resolve()
    proc = subprocess.run([sys.executable, str(gui_py), "--since", "20261225",
                           "--until", "20261231"], cwd=str(gui_py.parent),
                          capture_output=True, timeout=30)
    assert proc.returncode == 2
    assert b"YYYY-MM-DD" in proc.stdout


def _build_mixed_unpriced_local_root(root) -> None:
    """同一会话混用未定价平台模型与本地部署；另有纯本地、已计价+本地两个对照会话。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "hy4.1-flash-free", "name": "Hy", "url": "https://api.example.com"},
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
        {"id": "deepseek-flash", "name": "DeepSeek", "url": "https://api.deepseek.com"},
    ]), encoding="utf-8")
    ts = _ts(_today(), 10, 0)
    _write(root, "mixed_unpriced_local", [
        {"type": "ai-title", "content": "未定价加本地任务"},
        _usage(ts, "m1", "hy4.1-flash-free", 500_000, 100_000, 50_000, credit=4),
        _usage(ts, "m2", "qwen4-35b-a3b-custom", 200_000, 0, 20_000, credit=9,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    subdir = root / "projects" / "p" / "mixed_unpriced_local" / "subagents"
    subdir.mkdir(parents=True)
    (subdir / "agent-mix.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
        _usage(ts, "s1", "hy4.1-flash-free", 100_000, 0, 10_000, credit=1),
        _usage(ts, "s2", "qwen4-35b-a3b-custom", 50_000, 0, 5_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ]) + "\n", encoding="utf-8")
    _write(root, "pure_local", [
        {"type": "ai-title", "content": "纯本地任务"},
        _usage(ts, "l1", "qwen4-35b-a3b-custom", 300_000, 0, 30_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    _write(root, "priced_and_local", [
        {"type": "ai-title", "content": "已计价加本地任务"},
        _usage(ts, "p1", "deepseek-v4.1-flash", 1_000_000, 0, 100_000, credit=10),
        _usage(ts, "p2", "qwen4-35b-a3b-custom", 100_000, 0, 10_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])


def test_mixed_unpriced_and_local_shows_unpriced_not_zero(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_mixed_unpriced_local_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.cost_scope == "all"
        rows = {r["title"]: r for r in win.view_rows}
        mixed, pure = rows["未定价加本地任务"], rows["纯本地任务"]
        # 父会话用量含子 agent 的 2 条：未定价平台 1 + 本地 1（父）+ 未定价 1 + 本地 1（子）
        assert mixed["requests"] == 4 and mixed["all_requests"] == 4
        # 已计价请求数只含本地 ¥0 那两条，判定时必须剔除本地记录
        assert mixed["priced_requests"] == 2
        assert gui_app.local_requests(mixed) == 2
        assert gui_app.is_unpriced_only(mixed)
        assert gui_app.local_requests(pure) == 1 and not gui_app.is_unpriced_only(pure)

        def cost_cell(title):
            idx = next(i for i in range(win.table.rowCount())
                       if win.table.item(i, 1).text() == title)
            return win.table.item(idx, 11)

        text_item = cost_cell("未定价加本地任务")
        assert text_item.text() == "未定价" and "本地部署" in text_item.toolTip()
        assert cost_cell("纯本地任务").text() == "0.0000"
        assert float(cost_cell("已计价加本地任务").text()) > 0
        tip = win._subs_tooltip(mixed)
        assert "未定价" in tip and "0.0000" not in tip

        win.open_detail(mixed)
        qapp.processEvents()
        dlg = win.details["mixed_unpriced_local"]
        assert "4" in dlg.k_req.value.text()
        assert dlg.tbl.item(0, 6).text() == "未定价"
        assert "含未定价调用，不折算" in dlg.k_cost.sub.toolTip()
        # 全部口径下混合会话的主图空态要说清「未定价 + 本地部署」，不能只写未定价
        assert "未定价模型" in dlg.main_chart._empty
        assert "本地部署" in dlg.main_chart._empty
        dlg._on_mode("agents")
        qapp.processEvents()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 5).text() == "未定价"
        dlg._on_mode("daily")

        # 切到仅平台口径：同一混合会话也应显示「未定价」，纯本地会话不在口径内
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "wb"
        assert {r["title"] for r in win.view_rows} == {"未定价加本地任务", "已计价加本地任务"}
        assert cost_cell("未定价加本地任务").text() == "未定价"
        assert "未定价模型" in dlg.main_chart._empty
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "api"
        assert win.view_rows == []
    finally:
        win.close()
        qapp.processEvents()


def test_zero_cost_chart_states_explain_reason(qapp, tmp_path):
    # 1) 纯未定价 + 本地混合：主图空态说明「未定价 + 本地部署」，不是「暂无数据」
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    ts = _ts(_today(), 10, 0)
    (root / "models.json").write_text(json.dumps([
        {"id": "hy4.1-flash-free", "name": "Hy", "url": "https://api.example.com"},
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
    ]), encoding="utf-8")
    _write(root, "mix", [
        {"type": "ai-title", "content": "混合任务"},
        # 平台未定价且缺 credit：同时覆盖「全部口径零费用」与「积分指标零值」两种空态
        _usage(ts, "m1", "hy4.1-flash-free", 500_000, 0, 50_000),
        _usage(ts, "m2", "qwen4-35b-a3b-custom", 100_000, 0, 10_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.metric_key == "cost" and win.cost_scope == "all"
        assert win.chart_total.text() == "¥0.00"
        assert "未定价模型" in win.chart._empty and "本地部署" in win.chart._empty
        assert "暂无数据" not in win.chart._empty
        # 消费金额 KPI 副标题也要说明含未定价调用，而不是只显示 ¥0.00
        assert "未定价" in win.kpi_cost.sub.toolTip() and "不折算" in win.kpi_cost.sub.toolTip()
        win.toggle_cost_scope()  # 仅平台：只有未定价平台调用
        qapp.processEvents()
        assert "未定价模型" in win.chart._empty and "本地部署" not in win.chart._empty
        win.toggle_cost_scope()  # 自付 API：该口径没有任何调用 → 保持暂无数据
        qapp.processEvents()
        assert win.chart._empty == "当前时间范围内暂无数据"

        # 积分指标：有调用但没有 credit → 说明未消耗积分而不是暂无数据
        win.toggle_cost_scope()  # 回到全部调用
        win.metric_seg.set_value("credits")
        win.on_metric_changed("credits")
        qapp.processEvents()
        assert "未消耗积分" in win.chart._empty
    finally:
        win.close()
        qapp.processEvents()

    # 2) 纯本地部署：主看板与详情都说明本地 ¥0 计，明细费用列仍显示 0.0000
    root2 = tmp_path / "wb2"
    (root2 / "models.json").parent.mkdir(parents=True, exist_ok=True)
    (root2 / "models.json").write_text(json.dumps([
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
    ]), encoding="utf-8")
    _write(root2, "local", [
        {"type": "ai-title", "content": "纯本地任务"},
        _usage(ts, "l1", "qwen4-35b-a3b-custom", 300_000, 0, 30_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    win2 = gui_app.MainWindow(_opts(root2))
    try:
        assert wait_until(qapp, lambda: win2.last_snap is not None)
        win2.on_range_changed("7d")
        qapp.processEvents()
        assert win2.chart_total.text() == "¥0.00"
        assert "本地部署" in win2.chart._empty and "暂无数据" not in win2.chart._empty
        row = win2.view_rows[0]
        assert row["requests"] == 1 and gui_app.local_requests(row) == 1
        win2.open_detail(row)
        qapp.processEvents()
        dlg = win2.details["local"]
        assert "本地部署" in dlg.main_chart._empty
        assert dlg.tbl.item(0, 6).text() == "0.0000"
        # 切到仅平台：该口径无调用，仍应是「没有这个任务的用量」
        win2.toggle_cost_scope()
        qapp.processEvents()
        assert dlg.main_chart._empty == "该时间范围内没有这个任务的用量"
    finally:
        win2.close()
        qapp.processEvents()


def test_detail_unpriced_empty_state_in_wb_and_api_scope(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        rows = {r["sid"]: r for r in win.view_rows}
        win.open_detail(rows["platform_unpriced"])
        qapp.processEvents()
        dlg = win.details["platform_unpriced"]
        win.toggle_cost_scope()  # 仅平台
        qapp.processEvents()
        assert "1" in dlg.k_req.value.text()
        assert "未定价模型" in dlg.main_chart._empty
        assert "没有这个任务的用量" not in dlg.main_chart._empty
        assert dlg.tbl.item(0, 6).text() == "未定价"
        assert sum(p["value"] for p in dlg.req_chart._points) == 1

        win.toggle_cost_scope()  # 自付 API
        qapp.processEvents()
        win.open_detail(rows["api_unpriced"])
        qapp.processEvents()
        dlg2 = win.details["api_unpriced"]
        assert "1" in dlg2.k_req.value.text()
        assert "未定价模型" in dlg2.main_chart._empty
        assert "没有这个任务的用量" not in dlg2.main_chart._empty
        assert dlg2.tbl.item(0, 6).text() == "未定价"
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- R5 复审低危修复
def test_legacy_bucket_fallback_survives_sum_buckets():
    old = {"requests": 2, "prompt": 1000, "hit": 500, "miss": 500, "output": 100,
           "total": 1100, "cost": 0.5, "cost_wb": 0.5, "cost_api": 0.0,
           "tokens_wb": 1100, "tokens_api": 0, "tokens_local": 0,
           "peak": 1, "offpeak": 1, "credit": 12.0, "credit_recs": 2, "no_credit": 0}
    direct = gui_app.scoped_usage(old, "all")
    assert direct["requests"] == 2 and direct["credit"] == 12.0
    assert direct["credit_records"] == 2 and direct["no_credit_records"] == 0
    agg = gui_app.sum_buckets({0: old}, [0])
    assert agg.get("_legacy") is True
    # 聚合后预填的 0 键不得遮蔽旧桶回退
    via = gui_app.scoped_usage(agg, "all")
    assert via["requests"] == 2 and via["total"] == 1100
    assert via["credit"] == 12.0 and via["credit_records"] == 2
    assert gui_app.scoped_usage(agg, "wb")["requests"] == 0
    # 新桶带 all_* 字段，不打标记，正常走新口径
    new_agg = gui_app.sum_buckets({0: core.new_daily()}, [0])
    assert "_legacy" not in new_agg
    assert gui_app.scoped_usage(new_agg, "all")["requests"] == 0


def test_model_view_canonical_collision_and_zero_call_scope(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    # 端点指向本机：无 rmid 的调用按平台未定价，custom-local 调用按本地 ¥0，二者落入同一规范模型桶
    (root / "models.json").write_text(json.dumps([
        {"id": "hy4.1-flash-free", "name": "HyLocal", "url": "http://127.0.0.1:18180"},
    ]), encoding="utf-8")
    ts = _ts(_today(), 10, 0)
    _write(root, "p_mix", [
        {"type": "ai-title", "content": "规范名碰撞任务"},
        _usage(ts, "p1", "hy4.1-flash-free", 500_000, 0, 50_000, credit=4),
        _usage(ts, "p2", "hy4.1-flash-free-custom", 100_000, 0, 10_000, credit=8,
               request_model_id="custom-local:hy4.1-flash-free"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        win.model_box.setCurrentText("hy4.1-flash")
        qapp.processEvents()
        assert win.model_filter == "hy4.1-flash"
        row_all = win.view_rows[0]
        assert row_all["requests"] == 2 and gui_app.local_requests(row_all) == 1
        assert win.table.item(0, 11).text() == "未定价"

        win.toggle_cost_scope()  # 仅平台：只含平台未定价那条，不得因本地 ¥0 记录显示 0.0000
        qapp.processEvents()
        assert win.cost_scope == "wb"
        row_wb = win.view_rows[0]
        assert row_wb["requests"] == 1 and row_wb["priced_requests"] == 0
        assert win.table.item(0, 11).text() == "未定价"

        win.open_detail(row_wb)
        qapp.processEvents()
        dlg = win.details["p_mix"]
        assert dlg.dscope_btn.text() == "仅平台"
        assert "未定价" in dlg.main_chart._empty
        assert "没有这个任务的用量" not in dlg.main_chart._empty
        assert dlg.tbl.item(0, 6).text() == "未定价"

        # 自付 API 口径下该模型没有任何调用：主图与 KPI 显示无用量，而不是未定价模型文案
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "api" and win.view_rows == []
        assert ">0</span>" in dlg.k_req.value.text()
        assert dlg.tbl.rowCount() == 0
        assert dlg.main_chart._empty == "该时间范围内没有这个任务的用量"
    finally:
        win.close()
        qapp.processEvents()


def test_model_view_daily_rows_distinguish_unpriced_day_and_local_day(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "hy4.1-flash-free", "name": "HyLocal", "url": "http://127.0.0.1:18180"},
    ]), encoding="utf-8")
    today = _today()
    d1 = today - timedelta(days=1)
    _write(root, "md_mix", [
        {"type": "ai-title", "content": "模型视图多日未定价与本地"},
        _usage(_ts(d1, 10, 0), "d1p", "hy4.1-flash-free", 500_000, 0, 50_000, credit=4),
        _usage(_ts(today, 10, 0), "d2l", "hy4.1-flash-free-custom", 100_000, 0, 10_000,
               credit=77, request_model_id="custom-local:hy4.1-flash-free"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        win.model_box.setCurrentText("hy4.1-flash")
        qapp.processEvents()
        row = win.view_rows[0]
        # 整会话含未定价平台调用 → 任务行显示未定价并在模型列标注
        assert gui_app.is_unpriced_only(row)
        assert win.table.item(0, 11).text() == "未定价"
        assert "未定价" in win.table.item(0, 2).toolTip()
        assert gui_app.model_info(row)[1]

        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details["md_mix"]
        dmap = {dlg.tbl.item(i, 0).text(): dlg.tbl.item(i, 6).text()
                for i in range(dlg.tbl.rowCount())}
        # 未定价平台调用那天显示未定价；仅本地部署（¥0）那天仍显示 0.0000
        assert dmap.get(d1.isoformat()) == "未定价"
        assert dmap.get(today.isoformat()) == "0.0000"
        assert "未定价" in dlg.main_chart._empty
    finally:
        win.close()
        qapp.processEvents()


def test_hourly_and_self_api_mixed_unpriced_local(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
        {"id": "hy4.1-flash-free", "name": "Hy", "url": "https://api.example.com"},
    ]), encoding="utf-8")
    today = _today()
    ts = _ts(today, 10, 0)
    _write(root, "p_hourly", [
        {"type": "ai-title", "content": "按小时混合任务"},
        _usage(ts, "h1", "hy4.1-flash-free", 500_000, 0, 50_000, credit=4),
        _usage(ts, "h2", "qwen4-35b-a3b-custom", 100_000, 0, 10_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    _write(root, "p_api", [
        {"type": "ai-title", "content": "自付未定价加本地任务"},
        _usage(ts, "a1", "hy4.1-flash-free", 300_000, 0, 30_000, credit=6,
               request_model_id="custom-local:hy4.1-flash-free"),
        _usage(ts, "a2", "qwen4-35b-a3b-custom", 100_000, 0, 10_000,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("today")
        qapp.processEvents()
        rows = {r["title"]: r for r in win.view_rows}
        for title in ("按小时混合任务", "自付未定价加本地任务"):
            assert gui_app.is_unpriced_only(rows[title]), title
        idx = next(i for i in range(win.table.rowCount())
                   if win.table.item(i, 1).text() == "自付未定价加本地任务")
        assert win.table.item(idx, 11).text() == "未定价"

        # 按小时详情（今天预设）：逐小时行显示「未定价」，主图空态说明未定价
        win.open_detail(rows["按小时混合任务"])
        qapp.processEvents()
        dlg = win.details["p_hourly"]
        assert dlg._hourly_day() == today.isoformat()
        assert dlg.tbl.rowCount() >= 1
        assert {dlg.tbl.item(i, 6).text() for i in range(dlg.tbl.rowCount())} == {"未定价"}
        assert "未定价模型" in dlg.main_chart._empty

        win.toggle_cost_scope()  # -> 仅平台
        qapp.processEvents()
        win.toggle_cost_scope()  # -> 自付 API
        qapp.processEvents()
        assert win.cost_scope == "api"
        api_rows = {r["title"]: r for r in win.view_rows}
        assert set(api_rows) == {"自付未定价加本地任务"}
        assert api_rows["自付未定价加本地任务"]["requests"] == 1
        assert gui_app.is_unpriced_only(api_rows["自付未定价加本地任务"])
        idx = next(i for i in range(win.table.rowCount())
                   if win.table.item(i, 1).text() == "自付未定价加本地任务")
        assert win.table.item(idx, 11).text() == "未定价"
        win.open_detail(api_rows["自付未定价加本地任务"])
        qapp.processEvents()
        dlg2 = win.details["p_api"]
        assert dlg2.tbl.rowCount() >= 1
        assert {dlg2.tbl.item(i, 6).text() for i in range(dlg2.tbl.rowCount())} == {"未定价"}
        assert "未定价模型" in dlg2.main_chart._empty
    finally:
        win.close()
        qapp.processEvents()


def test_self_api_and_local_only_credit_wording(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "glm-5.3-flash", "name": "GLM", "url": "https://api.example.com"},
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
    ]), encoding="utf-8")
    ts = _ts(_today(), 10, 0)
    _write(root, "api_only", [
        {"type": "ai-title", "content": "自付任务"},
        _usage(ts, "a1", "glm-5.3-flash", 800_000, 400_000, 20_000, credit=99,
               request_model_id="custom-local:glm-5.3-flash"),
    ])
    _write(root, "local_only", [
        {"type": "ai-title", "content": "本地任务"},
        _usage(ts, "l1", "qwen4-35b-a3b-custom", 222_000, 100_000, 10_000, credit=77,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.cost_scope == "all"
        # 有调用但都是自付/本地：积分卡提示不消耗平台积分，而不是「该范围无用量」
        assert ">2</span>" in win.kpi_req.value.text()
        assert "不消耗平台积分" in win.kpi_credit.sub.toolTip()
        assert "无用量" not in win.kpi_credit.sub.toolTip()
        # 任务表积分列悬停不再误报「日志不含 credit」
        assert win.table.rowCount() == 2
        for i in range(win.table.rowCount()):
            assert win.table.item(i, 10).text() == "—"
            tip = win.table.item(i, 10).toolTip()
            assert "不消耗平台积分" in tip and "不含 credit" not in tip
        # 详情 KPI 副标题同样区分
        row = win.view_rows[0]
        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details[row["sid"]]
        assert "不消耗平台积分" in dlg.k_credit.sub.toolTip()
        assert "无用量" not in dlg.k_credit.sub.toolTip()
    finally:
        win.close()
        qapp.processEvents()


def test_zero_token_priced_call_not_mislabeled_unpriced(qapp, tmp_path):
    root = tmp_path / "wb"
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "hy4.1-flash-free", "name": "Hy", "url": "https://api.example.com"},
    ]), encoding="utf-8")
    ts = _ts(_today(), 10, 0)
    _write(root, "zt", [
        {"type": "ai-title", "content": "零token已计价加未定价自付"},
        _usage(ts, "z1", "deepseek-v4.1-flash", 0, 0, 0, credit=0),
        _usage(ts, "z2", "hy4.1-flash-free", 100_000, 0, 10_000, credit=1,
               request_model_id="custom-local:hy4.1-flash-free"),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.chart_total.text() == "¥0.00"
        # 同范围还有已计价（零 token）平台调用：不能写「只有未定价模型」
        assert win.chart._empty == "该范围调用费用为 ¥0"
        assert "含未定价调用，不折算" in win.kpi_cost.sub.toolTip()
        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["zt"]
        assert dlg.main_chart._empty == "该范围调用费用为 ¥0"
        assert "含未定价调用，不折算" in dlg.k_cost.sub.toolTip()
    finally:
        win.close()
        qapp.processEvents()
