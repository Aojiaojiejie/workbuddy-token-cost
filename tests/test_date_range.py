from __future__ import annotations

import calendar
import copy
import json
import os
import sys
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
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


# ---------------------------------------------------------------- 纯函数
def test_day_span_inclusive_and_swaps():
    assert gui_app.day_span(date(2026, 11, 28), date(2026, 12, 2)) == [
        "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"]
    assert gui_app.day_span(date(2026, 12, 2), date(2026, 11, 28)) == [
        "2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"]
    assert gui_app.day_span(date(2026, 12, 5), date(2026, 12, 5)) == ["2026-12-05"]


def test_compact_span_formatting():
    assert gui_app.compact_span(date(2026, 12, 5), date(2026, 12, 5)) == "2026-12-05"
    assert gui_app.compact_span(date(2026, 11, 28), date(2026, 12, 5)) == "11/28–12/05"
    assert gui_app.compact_span(date(2025, 12, 30), date(2026, 1, 2)) == \
        "2025/12/30–2026/01/02"


def test_preset_bounds():
    today = date(2026, 12, 19)
    assert gui_app.preset_bounds(today, "today") == (today, today)
    assert gui_app.preset_bounds(today, "7d") == (date(2026, 12, 13), today)
    assert gui_app.preset_bounds(today, "30d") == (date(2026, 11, 20), today)
    assert gui_app.preset_bounds(today, "all", date(2026, 10, 5)) == (date(2026, 10, 5), today)
    assert gui_app.preset_bounds(today, "all") == (today, today)
    assert gui_app.preset_bounds(today, "all", date(2027, 1, 1)) == (today, today)


# ---------------------------------------------------------------- 日期弹层
def test_popup_pick_presets_and_navigation(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, date(2026, 11, 20), today)
    try:
        assert popup.left_month == date(2026, 11, 1)
        assert popup._visible_range() == (date(2026, 11, 20), today)
        popup._shift(1)
        assert popup.left_month == date(2026, 11, 1)   # 已是最晚组合（11 月 + 12 月）
        popup._shift(-1)
        assert popup.left_month == date(2026, 10, 1)
        popup._shift(1)
        assert popup.left_month == date(2026, 11, 1)

        popup.pick_date(date(2026, 12, 5))
        assert popup.selecting and popup.start == popup.end == date(2026, 12, 5)
        popup.set_hover(date(2026, 12, 10))
        assert popup._visible_range() == (date(2026, 12, 5), date(2026, 12, 10))
        assert popup.days_lab.text() == "共 6 天"
        assert popup.start_lab.text() == "2026-12-05"
        assert popup.end_lab.text() == "2026-12-10"
        popup.pick_date(date(2026, 12, 3))             # 第二次点击早于起点时自动交换
        assert not popup.selecting
        assert (popup.start, popup.end) == (date(2026, 12, 3), date(2026, 12, 5))
        assert popup.days_lab.text() == "共 3 天"

        popup._apply_preset("last_month")
        assert (popup.start, popup.end) == (date(2026, 11, 1), date(2026, 11, 30))
        popup._apply_preset("month")
        assert (popup.start, popup.end) == (date(2026, 12, 1), today)
        popup._apply_preset("14d")
        assert (popup.start, popup.end) == (date(2026, 12, 6), today)
        popup._apply_preset("year")
        assert (popup.start, popup.end) == (date(2026, 1, 1), today)
    finally:
        popup.close()
        popup.deleteLater()


def test_popup_clamps_dates_and_emits_applied(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, date(2030, 1, 1), date(1999, 1, 1))
    got = []
    popup.applied.connect(lambda s, e: got.append((s, e)))
    try:
        assert (popup.start, popup.end) == (gui_app.MIN_RANGE_DATE, today)
        popup.pick_date(date(2026, 12, 1))
        popup.pick_date(date(2026, 11, 25))
        popup.apply()
        assert got == [(date(2026, 11, 25), date(2026, 12, 1))]
    finally:
        popup.close()
        popup.deleteLater()


def test_popup_apply_while_selecting_uses_single_day(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, date(2026, 12, 10), today)
    got = []
    popup.applied.connect(lambda s, e: got.append((s, e)))
    try:
        popup.pick_date(date(2026, 12, 7))
        assert popup.selecting
        popup.apply()
        assert got == [(date(2026, 12, 7), date(2026, 12, 7))]
    finally:
        popup.close()
        popup.deleteLater()


def test_calendar_day_hit_testing(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, today, today)
    try:
        cal = popup.left_cal
        assert (cal.year, cal.month) == (2026, 11)
        first_wd, _ = calendar.monthrange(2026, 11)
        row, col = divmod(first_wd + 27, 7)            # 2026-11-28
        pt = QPointF(col * cal.CELL_W + cal.CELL_W / 2,
                     cal.HEADER_H + cal.WEEK_H + row * cal.CELL_H + cal.CELL_H / 2)
        assert cal.day_at(pt) == date(2026, 11, 28)
        # 月初空白格不可选
        assert cal.day_at(QPointF(cal.CELL_W * 0.5, cal.HEADER_H + cal.WEEK_H + 1)) is None
        # 今天之后的日期不可选
        rcal = popup.right_cal
        first_wd_r, _ = calendar.monthrange(2026, 12)
        row, col = divmod(first_wd_r + 19, 7)          # 2026-12-20
        pt = QPointF(col * rcal.CELL_W + rcal.CELL_W / 2,
                     rcal.HEADER_H + rcal.WEEK_H + row * rcal.CELL_H + rcal.CELL_H / 2)
        assert rcal.day_at(pt) is None
    finally:
        popup.close()
        popup.deleteLater()


def test_calendar_mouse_click_and_nav_arrows(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, today, today)
    popup.show()
    try:
        qapp.processEvents()
        cal = popup.right_cal
        assert (cal.year, cal.month) == (2026, 12)

        def day_pos(c, year, month, day):
            first_wd, _ = calendar.monthrange(year, month)
            row, col = divmod(first_wd + day - 1, 7)
            return QPoint(col * c.CELL_W + c.CELL_W // 2,
                          c.HEADER_H + c.WEEK_H + row * c.CELL_H + c.CELL_H // 2)

        QTest.mouseClick(cal, Qt.LeftButton, Qt.NoModifier, day_pos(cal, 2026, 12, 10))
        qapp.processEvents()
        assert popup.selecting and popup.start == popup.end == date(2026, 12, 10)
        QTest.mouseClick(cal, Qt.LeftButton, Qt.NoModifier, day_pos(cal, 2026, 12, 5))
        qapp.processEvents()
        assert not popup.selecting
        assert (popup.start, popup.end) == (date(2026, 12, 5), date(2026, 12, 10))

        # 点击左日历的上一月箭头：双月视图整体前移
        left_cal = popup.left_cal
        QTest.mouseClick(left_cal, Qt.LeftButton, Qt.NoModifier, QPoint(13, 15))
        qapp.processEvents()
        assert popup.left_month == date(2026, 10, 1)
        # 双月视图联动前移
        assert (popup.left_cal.year, popup.left_cal.month) == (2026, 10)
        assert (popup.right_cal.year, popup.right_cal.month) == (2026, 11)
    finally:
        popup.close()
        popup.deleteLater()


# ---------------------------------------------------------------- 子 agent 按日聚合
def _ts(day: date, hour: int = 10, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=core.CN_TZ)
               .timestamp() * 1000)


def _usage(ts_ms: int, mid: str, *, model: str = "deepseek-v4.1-flash",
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


def _teammate(name: str) -> dict:
    return {"type": "message", "role": "user",
            "content": [{"type": "input_text",
                         "text": f'<teammate-message teammate_id="team-lead" '
                                 f'summary="Initial task assignment for {name}">go'
                                 f'</teammate-message>'}]}


def _write_jsonl(path, rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _make_ctx(root):
    args = SimpleNamespace(title="", include_pro=False, all_models=False, peak="auto",
                           exclude_current=False, top=0, list=False, csv="", json="",
                           offline=True, price_refresh=0, watch=0.0, count=0)
    return core.Context(args=args, root=root, price_book=copy.deepcopy(core.BUILTIN_PRICE_BOOK),
                        price_source="test", price_time=0.0, meta={}, meta_note=None,
                        active_ids=set(), excluded_active=set(), since=None, until=None,
                        holidays=set())


def test_sub_stats_in_range_uses_daily_buckets(tmp_path):
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "s1.jsonl", [
        {"type": "ai-title", "content": "Sub Range"},
        _usage(_ts(date(2026, 11, 11)), "m1"),
    ])
    _write_jsonl(root / "projects" / "p" / "s1" / "subagents" / "agent-grid.jsonl", [
        _teammate("grid"),
        _usage(_ts(date(2026, 11, 11)), "a1", prompt=2000, hit=1000, out=500, credit=3.0),
        _usage(_ts(date(2026, 11, 12)), "a2", prompt=1000, hit=1000, out=100, credit=1.5),
    ])
    snap = core.collect(_make_ctx(root))

    both = gui_app.sub_stats_in_range(snap, "s1", ["2026-11-11", "2026-11-12"])
    assert len(both) == 1 and both[0]["title"] == "grid"
    assert both[0]["requests"] == 2 and both[0]["total"] == 3600
    day1 = gui_app.sub_stats_in_range(snap, "s1", ["2026-11-11"])[0]
    assert day1["requests"] == 1 and day1["total"] == 2500
    assert day1["credit"] == pytest.approx(3.0)
    assert day1["models"]["deepseek-v4.1-flash"] == 1
    assert day1["peak_requests"] == 1 and day1["offpeak_requests"] == 0
    assert gui_app.sub_stats_in_range(snap, "s1", ["2026-11-10"]) == []


# ---------------------------------------------------------------- 主窗口 / 详情窗口集成
def test_main_window_custom_range_and_detail(qapp, tmp_path):
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    pdir = root / "projects" / "p"
    d1, d2, d3, d4 = (today - timedelta(days=n) for n in (20, 15, 10, 2))

    _write_jsonl(pdir / "alpha.jsonl", [
        {"type": "ai-title", "content": "Alpha 任务"},
        _usage(_ts(d1), "a1", credit=2.0),
        _usage(_ts(d2), "a2", prompt=2000, hit=1500, out=300, credit=4.0),
        _usage(_ts(d3, 20), "a3", credit=1.0),
        _usage(_ts(d4), "a4", prompt=500, hit=400, out=50, credit=0.5),
    ])
    _write_jsonl(pdir / "beta.jsonl", [
        {"type": "ai-title", "content": "Beta 任务"},
        _usage(_ts(d2), "b1", model="deepseek-v4-flash", credit=1.2),
        _usage(_ts(d4), "b2", model="glm-5.3-flash", credit=3.0),
    ])
    _write_jsonl(pdir / "alpha" / "subagents" / "agent-grid.jsonl", [
        _teammate("grid"),
        _usage(_ts(d1, 11), "g1", prompt=1500, hit=1000, out=200, credit=1.5),
        _usage(_ts(d3, 11), "g2", prompt=1200, hit=1000, out=100, credit=1.0),
    ])

    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.apply_custom_range(d1, d3)
        qapp.processEvents()
        assert win.range_key == "custom"
        assert win.range_btn.text() == f"{d1:%Y-%m-%d} → {d3:%Y-%m-%d}"
        assert win.range_btn.property("custom") is True
        assert all(not b.isChecked() for b in win.range_seg._group.buttons())
        assert win.range_note.text().endswith(f"{(d3 - d1).days + 1} 天")
        assert win.kpi_cost.sub._full.startswith(gui_app.compact_span(d1, d3))

        # 与核心层 --since/--until 独立采集的口径逐项对齐
        truth_ctx = replace(win.ctx, args=copy.copy(win.ctx.args), since=d1, until=d3)
        truth = core.collect(truth_ctx)
        got = {r["sid"]: r for r in win.rows}
        assert set(got) == {r["sid"] for r in truth.rows} == {"alpha", "beta"}
        for r in truth.rows:
            g = got[r["sid"]]
            assert g["requests"] == r["requests"]
            assert g["total"] == r["total"]
            assert g["cost"] == pytest.approx(r["cost"])
            assert g["credit"] == pytest.approx(r["credit"])
            assert g["all_requests"] == r["all_requests"]
        total_map, _, keys, hourly = win._range_source(win.last_snap)
        assert not hourly and keys == gui_app.day_span(d1, d3)
        assert len(win.chart._points) == (d3 - d1).days + 1
        assert win.chart_total.text() == f"¥{truth.total['cost']:,.2f}"
        assert gui_app.fmt_money(truth.total["cost"]) in win.kpi_cost.value.text()
        assert str((d3 - d1).days + 1) in win.chart_meta.text()

        # 子 agent 按区间统计：d1~d2 内 grid 只有 1 次请求，而非全期 2 次
        win.apply_custom_range(d1, d2)
        qapp.processEvents()
        alpha = next(r for r in win.view_rows if r["sid"] == "alpha")
        assert alpha["sub_in_range"] == 1
        assert alpha["sub_requests"] == 1
        assert alpha["sub_tokens"] == 1700
        assert alpha["_subs"][0]["title"] == "grid"

        # 导出只包含当前区间
        out_json = tmp_path / "range.json"
        msgs = win.export_to("json", str(out_json))
        assert msgs and msgs[0].startswith("JSON ->")
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["since"] == d1.isoformat() and payload["until"] == d2.isoformat()
        assert set(payload["daily"]) <= set(gui_app.day_span(d1, d2))
        assert {d1.isoformat(), d2.isoformat()} <= set(payload["daily"])
        truth2 = core.collect(replace(win.ctx, args=copy.copy(win.ctx.args),
                                      since=d1, until=d2))
        assert payload["total"]["requests"] == truth2.total["requests"]
        assert {s["sid"] for s in payload["sessions"]} == {"alpha", "beta"}
        out_csv = tmp_path / "range.csv"
        win.export_to("csv", str(out_csv))
        lines = out_csv.read_text(encoding="utf-8-sig").splitlines()
        assert len(lines) == 3 and "Alpha 任务" in lines[1] and "Beta 任务" in lines[2]

        # 详情窗口继承主看板的自定义区间，并可独立修改
        win.open_detail(alpha)
        qapp.processEvents()
        dlg = win.details["alpha"]
        assert dlg.range_key == "custom"
        assert (dlg.custom_start, dlg.custom_end) == (d1, d2)
        assert dlg.range_btn.text() == f"{d1:%Y-%m-%d} → {d2:%Y-%m-%d}"
        assert dlg.main_total.text() == gui_app.fmt_money(alpha["cost"])
        assert len(dlg._source()[1]) == (d2 - d1).days + 1
        assert all(not b.isChecked() for b in dlg.range_seg._group.buttons())
        assert not dlg.mode_seg.isHidden()
        dlg.mode_seg.set_value("agents")
        dlg._on_mode("agents")
        qapp.processEvents()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 0).text() == "grid"
        assert dlg.tbl.item(0, 2).text() == "1"
        assert "1 个" in dlg.sub_note.text()

        # 自定义单日为单日视图：按小时加载，详情窗口同样按小时
        dlg.apply_custom_range(d2, d2)
        qapp.processEvents()
        assert dlg.range_key == "custom"
        buckets2, keys2, hourly2, day2 = dlg._source()
        assert hourly2 is True and keys2 == list(range(24)) and day2 == d2.isoformat()
        alpha_d2 = core.collect(replace(win.ctx, args=copy.copy(win.ctx.args),
                                        since=d2, until=d2))
        alpha_d2_row = next(r for r in alpha_d2.rows if r["sid"] == "alpha")
        assert gui_app.sum_buckets(buckets2, keys2)["requests"] == alpha_d2_row["requests"]
        assert dlg.main_total.text() == gui_app.fmt_money(alpha_d2_row["cost"])
        assert dlg.detail_table_title.text() == "分时明细"
        assert dlg.range_meta.text() == f"· 按小时（{d2:%m-%d}）"

        # 回到预设区间后，自定义高亮取消
        win.on_range_changed("7d")
        qapp.processEvents()
        assert win.range_key == "7d"
        assert win.range_btn.text() == "日期范围"
        assert win.range_btn.property("custom") is False
        assert win.range_seg._buttons[win.range_seg._keys.index("7d")].isChecked()
    finally:
        win.close()
        qapp.processEvents()


def test_gui_cli_validates_since_until(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["gui_app.py", "--since", "2026-12-01"])
    assert gui_app.main() == 2
    assert "同时提供" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["gui_app.py", "--since", "2026-12-05",
                                      "--until", "2026-12-01"])
    assert gui_app.main() == 2
    assert "不能晚于" in capsys.readouterr().out


def test_popup_enter_key_applies(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, date(2026, 12, 1), date(2026, 12, 10))
    got = []
    popup.applied.connect(lambda s, e: got.append((s, e)))
    popup.show()
    try:
        popup.activateWindow()
        popup.setFocus()
        qapp.processEvents()
        QTest.keyClick(popup, Qt.Key_Return)
        qapp.processEvents()
        assert got == [(date(2026, 12, 1), date(2026, 12, 10))]
        assert not popup.isVisible()
    finally:
        popup.close()
        popup.deleteLater()


def test_detail_keeps_old_inherited_custom_range(qapp, tmp_path):
    today = datetime.now(core.CN_TZ).date()
    d1, d2 = today - timedelta(days=60), today - timedelta(days=55)
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "old.jsonl", [
        {"type": "ai-title", "content": "Old 任务"},
        _usage(_ts(d1), "o1", credit=1.0),
        _usage(_ts(d2), "o2", credit=2.0),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.apply_custom_range(d1, d2)
        qapp.processEvents()
        assert len(win.view_rows) == 1
        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["old"]
        # 继承的旧自定义区间有数据，不得被自动切换到近 30 天/全部
        assert dlg.range_key == "custom"
        assert (dlg.custom_start, dlg.custom_end) == (d1, d2)
        assert dlg.range_seg._group.checkedButton() is None
        assert len(dlg._source()[1]) == (d2 - d1).days + 1
        assert dlg.main_total.text() == gui_app.fmt_money(win.view_rows[0]["cost"])
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- 大跨度与边界
def test_clamp_range_bounds_and_swap():
    today = date(2026, 12, 19)
    assert gui_app.clamp_range(date(2026, 11, 25), date(2026, 12, 10), today) == (
        date(2026, 11, 25), date(2026, 12, 10))
    assert gui_app.clamp_range(date(2026, 12, 10), date(2026, 11, 25), today) == (
        date(2026, 11, 25), date(2026, 12, 10))
    assert gui_app.clamp_range(date(1990, 1, 1), date(2030, 1, 1), today) == (
        gui_app.MIN_RANGE_DATE, today)
    assert gui_app.clamp_range(date(2030, 1, 1), date(2030, 2, 1), today) == (today, today)
    assert gui_app.clamp_range(date(1990, 1, 1), date(1995, 1, 1), today) == (
        gui_app.MIN_RANGE_DATE, gui_app.MIN_RANGE_DATE)


def test_group_series_units_and_point_cap():
    start = date(2026, 1, 1)
    keys_10 = gui_app.day_span(start, start + timedelta(days=9))
    unit, groups = gui_app.group_series(keys_10, False)
    assert unit == "day" and len(groups) == 10

    keys_cross = gui_app.day_span(date(2025, 12, 20), date(2026, 1, 10))
    unit, groups = gui_app.group_series(keys_cross, False)
    assert unit == "day" and groups[0][0] == "25/12/20" and groups[-1][0] == "26/01/10"

    keys_365 = gui_app.day_span(start, start + timedelta(days=364))
    unit, groups = gui_app.group_series(keys_365, False)
    assert unit == "week" and len(groups) == 53
    assert sum(len(g[2]) for g in groups) == 365

    keys_1000 = gui_app.day_span(start, start + timedelta(days=999))
    unit, groups = gui_app.group_series(keys_1000, False)
    assert unit == "month" and len(groups) <= gui_app.CHART_MAX_POINTS
    assert sum(len(g[2]) for g in groups) == 1000

    keys_5000 = gui_app.day_span(date(2013, 1, 1), date(2013, 1, 1) + timedelta(days=4999))
    unit, groups = gui_app.group_series(keys_5000, False)
    assert unit == "year" and len(groups) == 14
    assert sum(len(g[2]) for g in groups) == 5000


def test_build_points_aggregates_values_and_credit_notes():
    start = date(2026, 1, 1)
    keys = gui_app.day_span(start, start + timedelta(days=399))   # 400 天 → 按周
    buckets = {}
    for i, k in enumerate(keys):
        buckets[k] = {"cost": 1.0, "requests": 1, "total": 10, "credit": 0.5,
                      "no_credit": 1 if i % 50 == 0 else 0}
    pts, unit, ngroups = gui_app.build_points(
        buckets, keys, False, "", lambda b: b["cost"], credit_note=True)
    assert unit == "week" and len(pts) == ngroups == len(gui_app.group_series(keys, False)[1])
    assert len(pts) <= gui_app.CHART_MAX_POINTS
    assert sum(p["value"] for p in pts) == pytest.approx(400.0)
    assert sum(1 for p in pts if "条无积分记录" in p["tip"]) == 8


def test_sub_stats_in_range_without_daily_archive_falls_back(tmp_path):
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "s1.jsonl", [
        {"type": "ai-title", "content": "Legacy"},
        _usage(_ts(date(2026, 11, 11)), "m1"),
    ])
    _write_jsonl(root / "projects" / "p" / "s1" / "subagents" / "agent-grid.jsonl", [
        _teammate("grid"),
        _usage(_ts(date(2026, 11, 11)), "a1", credit=1.0),
        _usage(_ts(date(2026, 11, 12)), "a2", credit=1.0),
    ])
    snap = core.collect(_make_ctx(root))
    legacy = replace(snap, sub_daily={})
    rows = gui_app.sub_stats_in_range(legacy, "s1", ["2026-11-11"])
    assert len(rows) == 1 and rows[0]["title"] == "grid"
    assert rows[0]["requests"] == 2        # 旧快照退回完整统计，与旧版行为一致
    assert gui_app.sub_stats_in_range(legacy, "s1", []) == []


def test_gui_startup_custom_range_and_future_clamp(qapp, tmp_path):
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "x.jsonl", [
        {"type": "ai-title", "content": "Startup"},
        _usage(_ts(date(2026, 12, 1)), "x1"),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="today",
                           since="2026-11-01", until="2099-01-01")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        today = date.fromisoformat(win.last_snap.today)
        assert win.range_key == "custom"
        assert (win.custom_start, win.custom_end) == (date(2026, 11, 1), today)
        assert win.range_btn.text() == f"2026-11-01 → {today:%Y-%m-%d}"
        assert all(not b.isChecked() for b in win.range_seg._group.buttons())
        # 弹层由按钮打开时定位在可用屏幕内，关闭后引用被清理
        win.open_range_popup()
        qapp.processEvents()
        popup = win._range_popup
        assert popup is not None and popup.isVisible()
        avail = QApplication.primaryScreen().availableGeometry()
        assert popup.x() >= avail.left() and popup.x() + popup.width() <= avail.right()
        assert popup.y() >= avail.top() and popup.y() + popup.height() <= avail.bottom()
        popup.close()
        wait_until(qapp, lambda: win._range_popup is None, timeout=2.0)
        assert win._range_popup is None
    finally:
        win.close()
        qapp.processEvents()


def test_all_range_export_has_no_bounds_and_detail_single_today(qapp, tmp_path):
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "today.jsonl", [
        {"type": "ai-title", "content": "Today 任务"},
        _usage(_ts(today, 0, 5), "t1", credit=1.0),
        _usage(_ts(today - timedelta(days=3)), "t2", credit=2.0),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        qapp.processEvents()
        assert win.range_key == "all"
        out = tmp_path / "all.json"
        win.export_to("json", str(out))
        payload = json.loads(out.read_text(encoding="utf-8"))
        assert payload["since"] is None and payload["until"] is None
        assert len(payload["sessions"]) == 1
        assert payload["total"]["requests"] == 2

        # 自定义范围为今天单日时与「今天」维度一致按小时加载，详情窗口同样按小时
        win.apply_custom_range(today, today)
        qapp.processEvents()
        truth_today = core.collect(replace(win.ctx, args=copy.copy(win.ctx.args),
                                           since=today, until=today))
        total_map, _, keys, hourly = win._range_source(win.last_snap)
        assert hourly is True and keys == list(range(24))
        assert gui_app.sum_buckets(total_map, keys)["requests"] == 1
        assert len(win.chart._points) == 24
        assert win.chart_meta.text() == f"· 按小时（{today:%m-%d}）"
        assert win.chart_total.text() == f"¥{truth_today.total['cost']:,.2f}"
        assert len(win.view_rows) == 1
        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["today"]
        dlg.apply_custom_range(today, today)
        qapp.processEvents()
        assert dlg.range_key == "custom"
        buckets, keys, hourly, day_iso = dlg._source()
        assert hourly is True and keys == list(range(24)) and day_iso == today.isoformat()
        assert gui_app.sum_buckets(buckets, keys)["requests"] == 1
        assert gui_app.sum_buckets(buckets, keys)["cost"] == pytest.approx(
            truth_today.total["cost"])
        assert dlg.main_total.text() == gui_app.fmt_money(truth_today.total["cost"])
        assert len(dlg.main_chart._points) == 24
    finally:
        win.close()
        qapp.processEvents()


def test_closing_windows_closes_open_range_popup(qapp, tmp_path):
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "c.jsonl", [
        {"type": "ai-title", "content": "Close 任务"},
        _usage(_ts(date(2026, 12, 1)), "c1"),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="all", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.open_range_popup()
        qapp.processEvents()
        popup = win._range_popup
        assert popup is not None and popup.isVisible()
        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["c"]
        dlg.open_range_popup()
        qapp.processEvents()
        dpopup = dlg._range_popup
        assert dpopup is not None and dpopup.isVisible()
        win.close()

        def _closed():
            if win._range_popup is not None:
                return False
            try:
                return dlg._range_popup is None and not dlg.isVisible()
            except RuntimeError:
                return True  # deleteLater 已执行

        wait_until(qapp, _closed, timeout=3.0)
        assert win._range_popup is None
        try:
            assert dlg._range_popup is None
        except RuntimeError:
            pass
        for p in (popup, dpopup):
            try:
                assert not p.isVisible()
            except RuntimeError:
                pass  # deleteLater 已执行
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- 任意单日分时视图
def test_single_day_iso_rules():
    today = "2026-12-21"
    d = date(2026, 12, 16)
    assert gui_app.single_day_iso("today", None, None, today) == today
    assert gui_app.single_day_iso("custom", d, d, today) == "2026-12-16"
    assert gui_app.single_day_iso("custom", d, d + timedelta(days=1), today) == ""
    assert gui_app.single_day_iso("custom", None, d, today) == ""
    assert gui_app.single_day_iso("7d", d, d, today) == ""
    assert gui_app.single_day_iso("all", d, d, today) == ""


def test_popup_single_day_summary_mentions_hourly(qapp):
    today = date(2026, 12, 19)
    popup = gui_app.DateRangePopup(None, today, date(2026, 12, 5), date(2026, 12, 5))
    try:
        assert popup.days_lab.text() == "共 1 天 · 按小时"
        assert "单日按小时" in popup.hint.text()
        popup.pick_date(date(2026, 12, 6))
        assert popup.selecting and popup.days_lab.text() == "共 1 天"
        popup.set_hover(date(2026, 12, 8))
        assert popup.days_lab.text() == "共 3 天"
        popup.pick_date(date(2026, 12, 8))
        assert not popup.selecting and popup.days_lab.text() == "共 3 天"
        popup.pick_date(date(2026, 12, 9))
        popup.pick_date(date(2026, 12, 9))
        assert popup.days_lab.text() == "共 1 天 · 按小时"
    finally:
        popup.close()
        popup.deleteLater()


def _seed_hourly_day(root, today: date) -> date:
    """构造历史单日 d 的分时数据：小时边界、同小时多条、子 agent、自付 API、未定价模型。"""
    d = today - timedelta(days=5)
    pdir = root / "projects" / "p"
    _write_jsonl(pdir / "alpha.jsonl", [
        {"type": "ai-title", "content": "Alpha 任务"},
        _usage(_ts(d, 0, 0), "a0", prompt=1_000_000, hit=800_000, out=100_000, credit=1.0),
        _usage(_ts(d, 9, 5), "a1", prompt=2_000_000, hit=1_500_000, out=300_000, credit=2.0),
        _usage(_ts(d, 9, 45), "a2", prompt=800_000, hit=400_000, out=200_000, credit=0.8),
        _usage(_ts(d, 14, 10), "a3", prompt=1_200_000, hit=1_000_000, out=150_000, credit=1.2),
        _usage(_ts(d, 23, 59), "a4", prompt=500_000, hit=500_000, out=50_000, credit=0.5),
        _usage(_ts(d - timedelta(days=1), 10, 0), "x1", prompt=3_000_000, hit=3_000_000,
               out=0, credit=9.0),
    ])
    _write_jsonl(pdir / "beta.jsonl", [
        {"type": "ai-title", "content": "Beta 任务"},
        _usage(_ts(d, 9, 20), "b1", model="deepseek-v4-flash", prompt=1_000_000,
               hit=700_000, out=120_000, credit=1.4),
        _usage(_ts(d, 9, 30), "b2", model="glm-5.3-flash", prompt=4_000_000, hit=0,
               out=500_000, credit=3.0),
        _usage(_ts(d, 15, 30), "b3", model="deepseek-flash", prompt=2_000_000, hit=0,
               out=1_000_000, request_model_id="custom-local:deepseek-flash"),
        # 平台调用但无 credit 字段：用于验证通用积分缺失提示只统计平台记录
        _usage(_ts(d, 14, 30), "b4", prompt=600_000, hit=300_000, out=100_000),
        _usage(_ts(d + timedelta(days=1), 8, 0), "n1", prompt=1_000_000, hit=1_000_000,
               out=0, credit=8.0),
    ])
    _write_jsonl(pdir / "alpha" / "subagents" / "agent-grid.jsonl", [
        _teammate("grid"),
        _usage(_ts(d, 11, 20), "g1", prompt=1_500_000, hit=1_000_000, out=200_000,
               credit=1.5),
        _usage(_ts(d - timedelta(days=1), 11, 20), "g2", prompt=1_200_000, hit=1_000_000,
               out=100_000, credit=1.0),
    ])
    return d


def test_historical_single_day_shows_hourly_chart(qapp, tmp_path):
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    d = _seed_hourly_day(root, today)
    day = d.isoformat()
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.apply_custom_range(d, d)
        qapp.processEvents()
        snap = win.last_snap

        total_map, _, keys, hourly = win._range_source(snap)
        assert hourly is True and keys == list(range(24))
        assert set(total_map) == {0, 9, 11, 14, 15, 23}
        assert gui_app.single_day_iso("custom", d, d, snap.today) == day

        # 与核心层 --since/--until 单独采集的结果逐项对齐（只含 d 当天）
        truth = core.collect(replace(win.ctx, args=copy.copy(win.ctx.args),
                                     since=d, until=d))
        assert truth.total["cost"] > 1 and truth.total["cost_wb"] > 1
        got = {r["sid"]: r for r in win.rows}
        assert set(got) == {r["sid"] for r in truth.rows} == {"alpha", "beta"}
        for r in truth.rows:
            g = got[r["sid"]]
            assert g["requests"] == r["requests"]
            assert g["total"] == r["total"]
            assert g["cost"] == pytest.approx(r["cost"])
            assert g["cost_wb"] == pytest.approx(r["cost_wb"])
            assert g["credit"] == pytest.approx(r["credit"])
            assert g["all_requests"] == r["all_requests"]

        # 主图：24 根小时柱、轴标签/悬停标题与今日维度同格式、金额与 KPI 一致
        assert win.chart_title.text() == "消费金额（CNY）"
        assert win.chart_meta.text() == f"· 按小时（{d:%m-%d}）"
        pts = win.chart._points
        assert len(pts) == 24
        assert [p["label"] for p in pts[:3]] == ["00:00", "01:00", "02:00"]
        assert pts[23]["label"] == "23:00"
        assert pts[9]["tip"] == f"{day} 09:00"
        assert pts[0]["value"] == pytest.approx(snap.hourly_total_by_day[day][0]["cost"])
        assert pts[9]["value"] == pytest.approx(snap.hourly_total_by_day[day][9]["cost"])
        assert {i for i, p in enumerate(pts) if p["value"] > 0} == {0, 9, 11, 14, 15, 23}
        assert sum(p["value"] for p in pts) == pytest.approx(truth.total["cost"])
        assert win.chart_total.text() == f"¥{truth.total['cost']:,.2f}"
        assert gui_app.fmt_money(truth.total["cost"]) in win.kpi_cost.value.text()
        assert win.chart._color.name().lower() == gui_app.ORANGE.lower()
        assert win.chart._style == "bar"
        assert win.range_note.text().endswith("1 天 · 按小时")
        assert "按小时" in win.table_hint.text()

        # 子 agent 精确到该日（仅 11:00 那次，不含前一天）
        alpha = got["alpha"]
        assert alpha["sub_in_range"] == 1
        assert alpha["sub_requests"] == 1 and alpha["sub_tokens"] == 1_700_000
        assert alpha["_subs"][0]["title"] == "grid"
        assert alpha["sub_cost"] == pytest.approx(alpha["_subs"][0]["cost"])

        # 四个指标都保持 24 小时点，合计与核心层一致
        metric_expect = {
            "requests": truth.total["requests"],
            "tokens": truth.total["total"],
            "credits": truth.total["credit"],
        }
        for key, expected in metric_expect.items():
            win.metric_seg.set_value(key)
            win.on_metric_changed(key)
            qapp.processEvents()
            assert win.chart_meta.text() == f"· 按小时（{d:%m-%d}）"
            assert len(win.chart._points) == 24
            assert sum(p["value"] for p in win.chart._points) == pytest.approx(expected)
            color, style = gui_app.METRIC_STYLE[key]
            assert win.chart._style == style
            assert win.chart._color.name().lower() == color.lower()
            assert win.chart_title.text() == win._metric_meta()[0]
            if key == "credits":
                assert "1 条无积分记录" in win.chart._points[14]["tip"]
                # 15:00 是自付 API（custom-local），不产生平台积分，也不算平台“无积分记录”
                assert "无积分记录" not in win.chart._points[15]["tip"]
        win.metric_seg.set_value("cost")
        win.on_metric_changed("cost")
        qapp.processEvents()

        # 金额口径三态：仅平台 → 仅自付 API → 全部调用，小时柱合计同步
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "仅平台"
        assert sum(p["value"] for p in win.chart._points) == pytest.approx(
            truth.total["cost_wb"])
        assert win.chart_total.text() == f"¥{truth.total['cost_wb']:,.2f}"
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "自付 API"
        assert sum(p["value"] for p in win.chart._points) == pytest.approx(
            truth.total["cost_api"])
        assert truth.total["cost_api"] > 0
        assert win.chart_total.text() == f"¥{truth.total['cost_api']:,.2f}"
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.scope_btn.text() == "全部调用"
        assert sum(p["value"] for p in win.chart._points) == pytest.approx(
            truth.total["cost"])

        # 与「今天」维度界面一致：同指标下颜色、样式、标题、24 点与轴标签格式相同
        snap_today = date.fromisoformat(snap.today)
        win.metric_seg.set_value("tokens")
        win.on_metric_changed("tokens")
        qapp.processEvents()
        single_style = (win.chart._color.name(), win.chart._style, win.chart_title.text(),
                        [p["label"] for p in win.chart._points])
        win.on_range_changed("today")
        qapp.processEvents()
        assert win._range_source(win.last_snap)[3] is True
        assert (win.chart._color.name(), win.chart._style, win.chart_title.text(),
                [p["label"] for p in win.chart._points]) == single_style
        assert win.chart_meta.text() == f"· 按小时（{snap_today:%m-%d}）"
        win.metric_seg.set_value("cost")
        win.on_metric_changed("cost")
        qapp.processEvents()
        win.apply_custom_range(d, d)
        qapp.processEvents()

        # 导出 JSON：单日导出携带该日分时桶，且合计与日桶一致
        out_json = tmp_path / "single-day.json"
        msgs = win.export_to("json", str(out_json))
        assert msgs and msgs[0].startswith("JSON ->")
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["since"] == day and payload["until"] == day
        assert list(payload["hourly_by_day"]) == [day]
        hours = payload["hourly_by_day"][day]
        assert sorted(hours, key=int) == ["0", "9", "11", "14", "15", "23"]
        assert sum(h["cost"] for h in hours.values()) == pytest.approx(truth.total["cost"])
        assert sum(h["requests"] for h in hours.values()) == truth.total["requests"]
        assert hours["9"]["requests"] == 4   # alpha 2 + beta 1(flash) + beta 1(glm 已定价)

        # 详情窗口继承单日：主图/子图/明细均按小时
        win.open_detail(alpha)
        qapp.processEvents()
        dlg = win.details["alpha"]
        assert dlg.range_key == "custom"
        assert (dlg.custom_start, dlg.custom_end) == (d, d)
        buckets, dkeys, dhourly, day_iso = dlg._source()
        assert dhourly is True and dkeys == list(range(24)) and day_iso == day
        assert sorted(buckets) == [0, 9, 11, 14, 23]          # 11:00 含子 agent 的 1 次请求
        alpha_truth = next(r for r in truth.rows if r["sid"] == "alpha")
        # 该日 = today-5，可能落在周末（全闲时，约 ¥5.9）或工作日（含高峰，>¥10）
        assert alpha_truth["cost"] > 5.5 and alpha_truth["requests"] == 6
        assert gui_app.sum_buckets(buckets, dkeys)["requests"] == alpha_truth["requests"]
        assert dlg.main_total.text() == gui_app.fmt_money(alpha_truth["cost"])
        assert dlg.range_meta.text() == f"· 按小时（{d:%m-%d}）"
        assert len(dlg.main_chart._points) == 24
        assert len(dlg.req_chart._points) == 24 and len(dlg.tok_chart._points) == 24
        assert dlg.main_chart._points[9]["value"] == pytest.approx(
            buckets[9]["cost"])
        assert dlg.detail_table_title.text() == "明细"        # 有子 agent 时可切换明细/子 agent
        assert dlg.mode_seg._buttons[0].text() == "分时明细"
        assert dlg.tbl.rowCount() == 5
        assert [dlg.tbl.item(i, 0).text() for i in range(5)] == [
            f"{day} 23:00", f"{day} 14:00", f"{day} 11:00",
            f"{day} 09:00", f"{day} 00:00"]
        assert dlg.tbl.item(3, 1).text() == "2"      # 09:00 两条合并
        assert dlg.tbl.item(2, 1).text() == "1"      # 11:00 子 agent 请求
        assert not dlg.mode_seg.isHidden()
        dlg.mode_seg.set_value("agents")
        dlg._on_mode("agents")
        qapp.processEvents()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 0).text() == "grid"
        assert dlg.tbl.item(0, 2).text() == "1"
        assert "1 个" in dlg.sub_note.text()

        # 详情窗口独立改选另一单日：仍按小时，金额与核心层对齐
        prev = d - timedelta(days=1)
        dlg.mode_seg.set_value("daily")
        dlg._on_mode("daily")
        dlg.apply_custom_range(prev, prev)
        qapp.processEvents()
        bprev, kprev, hprev, dayprev = dlg._source()
        assert hprev is True and kprev == list(range(24)) and dayprev == prev.isoformat()
        assert sorted(bprev) == [10, 11]
        truth_prev = core.collect(replace(win.ctx, args=copy.copy(win.ctx.args),
                                          since=prev, until=prev))
        prev_alpha = next(r for r in truth_prev.rows if r["sid"] == "alpha")
        # 费用按 token 价计算，与 credit 无固定换算；周五运行时前一天是闲时周末，约 ¥0.68。
        assert prev_alpha["cost"] > 0 and prev_alpha["credit"] == pytest.approx(10.0)
        assert dlg.main_total.text() == gui_app.fmt_money(prev_alpha["cost"])
        assert dlg.main_total.text() != "¥0.00"
        assert [dlg.tbl.item(i, 0).text() for i in range(dlg.tbl.rowCount())] == [
            f"{prev.isoformat()} 11:00", f"{prev.isoformat()} 10:00"]
        assert dlg.mode_seg._buttons[0].text() == "分时明细"

        # 详情窗口改回多日区间：恢复按天与「逐日明细」标签
        dlg.apply_custom_range(prev, d)
        qapp.processEvents()
        assert dlg._source()[2] is False
        assert dlg.mode_seg._buttons[0].text() == "逐日明细"
        assert "按天" in dlg.range_meta.text()
    finally:
        win.close()
        qapp.processEvents()


def test_single_day_empty_multi_day_and_startup_bounds(qapp, tmp_path):
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    d = _seed_hourly_day(root, today)
    empty = d - timedelta(days=10)
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)

        # 选中没有数据的单日：仍按小时，24 个零点（图表走空状态），表格为空
        win.apply_custom_range(empty, empty)
        qapp.processEvents()
        assert win._range_source(win.last_snap)[3] is True
        assert win.chart_meta.text() == f"· 按小时（{empty:%m-%d}）"
        assert len(win.chart._points) == 24
        assert all(p["value"] == 0 for p in win.chart._points)
        assert win.chart_total.text() == "¥0.00"
        assert win.view_rows == [] and win.table.rowCount() == 0
        assert win.range_btn.text() == f"{empty:%Y-%m-%d} → {empty:%Y-%m-%d}"
        assert win.range_btn.property("custom") is True
        assert win.range_note.text().endswith("1 天 · 按小时")

        # 多日区间仍按天展示，不出现「按小时」
        win.apply_custom_range(d - timedelta(days=1), d)
        qapp.processEvents()
        assert win._range_source(win.last_snap)[3] is False
        assert len(win.chart._points) == 2
        assert "按天" in win.chart_meta.text() and "2 天" in win.chart_meta.text()
        assert win.range_note.text().endswith("2 天")
        assert "按小时" not in win.range_note.text()
        assert "按小时" not in win.table_hint.text()
    finally:
        win.close()
        qapp.processEvents()

    # --since/--until 同一天启动：直接进入该日分时视图
    opts2 = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                            topmost=False, detail="", range="today",
                            since=d.isoformat(), until=d.isoformat())
    win2 = gui_app.MainWindow(opts2)
    try:
        win2.resize(1280, 900)
        assert wait_until(qapp, lambda: win2.last_snap is not None)
        assert win2.range_key == "custom"
        assert (win2.custom_start, win2.custom_end) == (d, d)
        assert win2._range_source(win2.last_snap)[3] is True
        assert win2.chart_meta.text() == f"· 按小时（{d:%m-%d}）"
        assert len(win2.chart._points) == 24
        assert sum(p["value"] for p in win2.chart._points) > 0
    finally:
        win2.close()
        qapp.processEvents()


def test_single_day_detail_unbilled_only_session(qapp, tmp_path):
    """单日只有未定价模型（仅有积分）时：主图走空状态，明细按小时展示积分。"""
    today = datetime.now(core.CN_TZ).date()
    d = today - timedelta(days=4)
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "gamma.jsonl", [
        {"type": "ai-title", "content": "Gamma 任务"},
        _usage(_ts(d, 13, 0), "g1", model="unknown-model-x", prompt=4000, hit=0,
               out=500, credit=2.5),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="30d", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.apply_custom_range(d, d)
        qapp.processEvents()
        snap = win.last_snap
        assert win._range_source(snap)[3] is True
        assert len(win.chart._points) == 24
        assert all(p["value"] == 0 for p in win.chart._points)
        assert win.chart_total.text() == "¥0.00"
        assert len(win.view_rows) == 1
        row = win.view_rows[0]
        # 全部调用口径含未定价记录：请求数如实统计为 1，费用列显示「未定价」
        assert row["requests"] == 1 and row["credit"] == pytest.approx(2.5)
        assert win.table.item(0, 11).text() == "未定价"
        assert "2.5" in win.kpi_credit.value.text()

        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details["gamma"]
        assert dlg.range_key == "custom" and (dlg.custom_start, dlg.custom_end) == (d, d)
        buckets, keys, hourly, day_iso = dlg._source()
        assert hourly and keys == list(range(24)) and day_iso == d.isoformat()
        assert set(buckets) == {13}
        assert dlg.main_total.text() == "¥0.00"
        assert "未定价模型" in dlg.main_chart._empty
        assert len(dlg.main_chart._points) == 24
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 0).text() == f"{d.isoformat()} 13:00"
        assert dlg.tbl.item(0, 1).text() == "1"
        assert dlg.tbl.item(0, 6).text() == "未定价"
        assert dlg.tbl.item(0, 5).text() == "2.5"
        assert "2.5" in dlg.k_credit.value.text()
        assert dlg.mode_seg.isHidden()
    finally:
        win.close()
        qapp.processEvents()


def test_hourly_view_falls_back_to_legacy_today_fields(qapp, tmp_path):
    """只带旧字段的快照：今天视图回退到旧字段，新按日字段缺失时历史单日为空而非崩溃。"""
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "legacy.jsonl", [
        {"type": "ai-title", "content": "Legacy 任务"},
        _usage(_ts(today, 12, 0), "l1", prompt=2_000_000, hit=1_000_000,
               out=1_000_000, credit=1.5),
        _usage(_ts(today, 12, 30), "l2", prompt=2_000_000, hit=0, out=1_000_000,
               credit=1.5),
        _usage(_ts(today - timedelta(days=1), 12, 0), "l3", credit=0.5),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="today", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        snap = win.last_snap
        assert snap.today == today.isoformat()
        legacy = replace(snap, hourly_total_by_day={}, hourly_by_session_day={},
                         all_hourly_by_session_day={})
        assert gui_app.hourly_view(legacy, snap.today) == gui_app.hourly_view(snap, snap.today)
        assert gui_app.hourly_view(legacy, (today - timedelta(days=1)).isoformat())[0] == {}

        win.on_snapshot((legacy, 2), keep_prev=True)
        qapp.processEvents()
        assert win.last_snap is legacy
        total_map, by_sid, keys, hourly = win._range_source(legacy)
        assert hourly is True and keys == list(range(24))
        assert sorted(total_map) == [12] and by_sid["legacy"][12]["requests"] == 2
        assert len(win.chart._points) == 24
        assert sum(p["value"] for p in win.chart._points) > 0
        assert len(win.view_rows) == 1 and win.view_rows[0]["sid"] == "legacy"
        assert win.chart_total.text() != "¥0.00"

        win.open_detail(win.view_rows[0])
        qapp.processEvents()
        dlg = win.details["legacy"]
        b, k, h, day_iso = dlg._source()
        assert h is True and day_iso == snap.today and sorted(b) == [12]
        assert gui_app.sum_buckets(b, k)["requests"] == 2
        assert len(dlg.main_chart._points) == 24
        assert dlg.main_total.text() != "¥0.00"
        assert "3.0" in dlg.k_credit.value.text()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 0).text() == f"{snap.today} 12:00"
    finally:
        win.close()
        qapp.processEvents()


def test_detail_all_range_tooltip_matches_daily_source(qapp, tmp_path):
    """「全部」在某任务仅有今天数据时有效范围收缩为 1 天，但视图仍按天，提示不得误标按小时。"""
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "wb"
    _write_jsonl(root / "projects" / "p" / "only_today.jsonl", [
        {"type": "ai-title", "content": "OnlyToday 任务"},
        _usage(_ts(today, 12, 0), "o1", prompt=2_000_000, hit=1_000_000, out=1_000_000,
               credit=1.0),
    ])
    opts = SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range="all", since="", until="")
    win = gui_app.MainWindow(opts)
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        assert win.range_key == "all"
        win.open_detail(win.rows[0])
        qapp.processEvents()
        dlg = win.details["only_today"]
        assert dlg.range_key == "all"
        assert dlg._effective_range() == (today, today)
        assert dlg._hourly_day() == ""
        assert dlg._source()[2] is False
        assert "按小时" not in dlg.range_btn.toolTip()
        assert "（1 天）" in dlg.range_btn.toolTip()
        assert dlg.range_meta.text().startswith("· 按天")
        assert dlg.main_total.text() != "¥0.00"

        # 切到「今天」预设：同一任务按小时，提示与数据源一致
        dlg._on_range("today")
        qapp.processEvents()
        assert dlg._source()[2] is True
        assert "按小时" in dlg.range_btn.toolTip()
        assert dlg.range_meta.text() == f"· 按小时（{today:%m-%d}）"
        assert len(dlg.main_chart._points) == 24

        # 切回「全部」：提示恢复不带按小时
        dlg._on_range("all")
        qapp.processEvents()
        assert dlg._source()[2] is False
        assert "按小时" not in dlg.range_btn.toolTip()
        assert dlg.range_meta.text().startswith("· 按天")
    finally:
        win.close()
        qapp.processEvents()
