"""V7.0.1 回归：使用报告入口迁移到主窗口、滚轮缩放双向（含触控板 pixelDelta 兜底）。"""
from __future__ import annotations

import os
from datetime import date, datetime, timedelta

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import _usage, _write  # noqa: E402
from test_v60 import (  # noqa: E402
    _REAL_WINDOW24_BOUNDS, _build_window_root, _ctx_of, _make_win, _settle, _ts_floor_minute,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


def test_report_entry_moved_to_main_window(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    win.show()
    _settle(qapp)
    try:
        # 主界面第一行有报告入口
        assert win.report_btn.text() == "生成使用报告"
        assert win.toolbar_card.isAncestorOf(win.report_btn)
        assert win.report_btn.isVisible()
        # 价格变化窗口不再有报告入口与生成方法
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        assert not hasattr(pw, "report_btn")
        assert not hasattr(pw, "generate_usage_report")
        assert not any(b.text() == "生成使用报告" for b in pw.findChildren(QPushButton))
        # 主窗口按钮生成报告：日期范围沿用主界面当前区间（7d），且不影响价格窗口
        win.report_btn.click()
        qapp.processEvents()
        rw = win._report_window
        assert rw is not None
        today = date.fromisoformat(win.last_snap.today)
        expected_keys = [(today - timedelta(days=6 - i)).isoformat() for i in range(7)]
        assert rw.report["keys"] == expected_keys
        assert rw.report["totals"]["active_days"] > 0
        # 主界面切换模型不影响已冻结报告
        before = dict(rw.report["totals"])
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        qapp.processEvents()
        assert win._report_window is rw and rw.report["totals"] == before
        rw.close()
        qapp.processEvents()
        assert win._report_window is None
        pw.close()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


def _wheel(chart, dy, x=None, pixel=False):
    cx = chart._plot.left() + chart._plot.width() * 0.5 if x is None else x
    if pixel:
        ev = QWheelEvent(QPointF(cx, 60), QPointF(cx, 60), QPoint(0, dy), QPoint(0, 0),
                         Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    else:
        ev = QWheelEvent(QPointF(cx, 60), QPointF(cx, 60), QPoint(0, 0), QPoint(0, dy),
                         Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(chart, ev)
    return ev


def test_wheel_zoom_in_and_out_expands_range(qapp):
    d0 = date(2026, 10, 6)
    n = 30
    labels = [f"{(d0 + timedelta(days=i)):%m/%d}" for i in range(n)]
    tips = [str(d0 + timedelta(days=i)) for i in range(n)]
    charts = [
        ("mlc", gui_app.MultiLineChart()),
        ("ts", gui_app.TimeSeriesChart(gui_app.ORANGE, "bar", zoomable=True)),
    ]
    for name, chart in charts:
        chart.resize(720, 260)
        if name == "mlc":
            chart.set_data(labels, tips, [{"name": "all", "color": gui_app.ORANGE,
                                           "values": [float(i + 1) for i in range(n)]}])
        else:
            chart.set_data([{"label": labels[i], "tip": tips[i], "value": float(i + 1)}
                            for i in range(n)])
        chart.show()
        _settle(qapp, 4)
        chart.set_zoom_armed(True)
        _settle(qapp, 2)
        # 未缩放时窗口为全量
        assert chart.visible_range() == (0, n - 1)
        # 滚轮向上连续缩小日期范围
        counts_in = []
        for _ in range(3):
            _wheel(chart, 120)
            lo, hi = chart.visible_range()
            counts_in.append(hi - lo + 1)
        assert counts_in[-1] < counts_in[0] < n
        # 滚轮向下：逐步扩大日期范围并最终恢复全量
        counts = [counts_in[-1]]
        for _ in range(20):
            _wheel(chart, -120)
            lo, hi = chart.visible_range()
            counts.append(hi - lo + 1)
            if counts[-1] == n:
                break
        assert counts[-1] == n
        assert all(b >= a for a, b in zip(counts, counts[1:])), counts
        assert len(set(counts)) >= 3, counts
        # 触控板 pixelDelta（angleDelta 为 0）两个方向都能缩放
        _wheel(chart, 40, pixel=True)
        lo, hi = chart.visible_range()
        cp = hi - lo + 1
        assert cp < n
        _wheel(chart, -120, pixel=True)
        _wheel(chart, -120, pixel=True)
        lo2, hi2 = chart.visible_range()
        assert hi2 - lo2 + 1 > cp
        chart.close()
        _settle(qapp, 2)


def _write_days(root, days, model="glm-5.3-flash"):
    rows = [{"type": "ai-title", "content": "缩放测试"}]
    for n, d in enumerate(days):
        ts = int(datetime(d.year, d.month, d.day, 12, 0, tzinfo=core.CN_TZ).timestamp() * 1000)
        rows.append(_usage(ts, f"m{n}", model, 1_000_000, 0, 0, credit=10))
    _write(root, "s1", rows)
    return rows


def _chart_has_data(chart):
    return any(v is not None for s in chart._series for v in (s.get("values") or []))


def test_price_window_wheel_steps_time_range_and_hourly(qapp, tmp_path):
    """价格窗口滚轮阶梯：30→14→7→3→1 天→单日分时，反向扩回 1→3→7→14→30→60→90→180→365→全部。"""
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "ladder"
    days = [today - timedelta(days=399 - i) for i in range(400)]
    rows = _write_days(root, days)
    # 今天额外两笔不同单价（09 时 8.0、15 时 4.0）用于验证单日分时逐小时值
    for h, prompt, mid in ((9, 1_000_000, "h9"), (15, 500_000, "h15")):
        ts = int(datetime(today.year, today.month, today.day, h, 0,
                          tzinfo=core.CN_TZ).timestamp() * 1000)
        rows.append(_usage(ts, mid, "glm-5.3-flash", prompt, 0, 0, credit=10))
    _write(root, "s1", rows)
    snap = core.collect(_ctx_of(root))
    pw = gui_app.PriceChangeWindow(None)
    pw.resize(1100, 860)
    pw.show()
    pw.set_snapshot(snap)
    _settle(qapp, 8)
    try:
        # 默认近 30 天
        assert pw.range_key == "30d"
        start, end = pw._current_window(snap)
        assert (end - start).days + 1 == 30
        anchor = today - timedelta(days=10)
        # 真实滚轮事件走图表回调：向上缩小时间范围（30→14），选中态保持
        ch = pw.main_chart
        ch.set_zoom_armed(True)
        _settle(qapp, 4)
        x = ch._plot.left() + ch._plot.width() * 0.5
        _wheel(ch, 120, x=x)
        _settle(qapp, 4)
        start1, end1 = pw._current_window(snap)
        assert (end1 - start1).days + 1 == 14
        assert ch._armed and pw.range_key == "custom" and not pw._hourly_mode
        # 继续向上：14→7→3→1→单日分时
        pw._on_range("30d")
        _settle(qapp, 3)
        pw._on_range_zoom(1, anchor.isoformat())  # 30→14
        expect = [14, 7, 3, 1]
        for exp in expect:
            s, e = pw._current_window(snap)
            assert (e - s).days + 1 == exp, ((s, e), exp)
            assert s <= anchor <= e
            assert not pw._hourly_mode
            assert _chart_has_data(pw.main_chart)
            if exp > 1:
                pw._on_range_zoom(1, anchor.isoformat())
        # 此时为单日（1 天），再向上进入单日分时
        s, e = pw._current_window(snap)
        assert s == e == anchor
        pw._on_range_zoom(1, anchor.isoformat())
        assert pw._hourly_mode and pw._current_window(snap) == (anchor, anchor)
        assert pw.main_chart._labels == [f"{h:02d}:00" for h in range(24)]
        vals = pw.main_chart._series[0]["values"]
        assert len(vals) == 24 and vals[12] == pytest.approx(8.0)
        assert "单日分时" in pw.hero_meta.text() and "单日分时" in pw.range_meta.text()
        # 已是最细粒度：继续向上不变
        pw._on_range_zoom(1, anchor.isoformat())
        assert pw._hourly_mode and pw._current_window(snap) == (anchor, anchor)
        # 向下：分时→单日→3→7→14→30→60→90→180→365→全部(400)
        out_spans = [1, 3, 7, 14, 30, 60, 90, 180, 365, 400]
        pw._on_range_zoom(-1, anchor.isoformat())
        assert not pw._hourly_mode
        for exp in out_spans:
            s, e = pw._current_window(snap)
            assert (e - s).days + 1 == exp, ((s, e), exp)
            assert _chart_has_data(pw.main_chart)
            assert len(pw.main_chart._labels) == exp
            pw._on_range_zoom(-1, anchor.isoformat())
        # 已是全部可用数据：再向下不越界
        assert pw._current_window(snap) == (today - timedelta(days=399), today)
        # 双击主图恢复全部范围
        class _Btn:
            def button(self):
                return Qt.LeftButton

            def accept(self):
                pass

            def ignore(self):
                pass
        pw.main_chart.set_zoom_armed(True)
        pw.main_chart.mouseDoubleClickEvent(_Btn())
        _settle(qapp, 4)
        assert pw.range_key == "all" and not pw._hourly_mode
        assert pw._current_window(snap) == (today - timedelta(days=399), today)
        assert pw.main_chart._armed

        # 今日单日分时逐小时数值：09 时 8.0（1M 未命中 / 10 积分）、15 时 4.0、12 时 8.0
        pw.apply_custom_range(today, today)
        _settle(qapp, 4)
        pw.main_chart.set_zoom_armed(True)
        pw._on_range_zoom(1, today.isoformat())
        assert pw._hourly_mode
        hv = pw.main_chart._series[0]["values"]
        assert hv[9] == pytest.approx(8.0)
        assert hv[12] == pytest.approx(8.0)
        assert hv[15] == pytest.approx(4.0)
        assert hv[0] is None and hv[23] is None
        assert pw.main_chart._labels[0] == "00:00" and len(pw.main_chart._labels) == 24
        assert pw.credit_meta.text() == "积分/时" and pw.cost_meta.text() == "元/时"
        # 切回日预设会退出分时模式
        pw._on_range("7d")
        _settle(qapp, 4)
        assert not pw._hourly_mode and pw.range_key == "7d"
        assert len(pw.main_chart._labels) == 7
    finally:
        pw.close()
        _settle(qapp, 2)


def test_price_window_zoom_anchor_sparse_never_empty(qapp, tmp_path):
    """光标落在缺数据日时，缩放窗口向最近有效日靠拢，任何一级都不出现空图。"""
    today = datetime.now(core.CN_TZ).date()
    root = tmp_path / "sparse"
    valid = [today - timedelta(days=60), today - timedelta(days=2), today]
    _write_days(root, valid)
    snap = core.collect(_ctx_of(root))
    pw = gui_app.PriceChangeWindow(None)
    pw.resize(1000, 800)
    pw.show()
    pw.set_snapshot(snap)
    _settle(qapp, 6)
    try:
        pw._on_range_zoom_reset()
        _settle(qapp, 3)
        gap_anchor = (today - timedelta(days=30)).isoformat()
        # 从全部（61 天）一路向上缩到分时，锚点一直在缺口日
        for _ in range(10):
            pw._on_range_zoom(1, gap_anchor)
            _settle(qapp, 2)
            s, e = pw._current_window(snap)
            assert any(s <= d <= e for d in valid), (s, e)
            assert _chart_has_data(pw.main_chart)
        assert pw._hourly_mode
        s, e = pw._current_window(snap)
        assert s == e and s in valid
        assert _chart_has_data(pw.main_chart)
        # 再一路向下扩大回全部，始终有数据
        for _ in range(12):
            pw._on_range_zoom(-1, gap_anchor)
            _settle(qapp, 2)
            assert _chart_has_data(pw.main_chart)
        assert pw._current_window(snap) == (today - timedelta(days=60), today)
    finally:
        pw.close()
        _settle(qapp, 2)


def test_zoom_step_count_boundaries():
    f = gui_app.zoom_step_count
    assert f(30, 30, 1.0) == 24
    assert f(30, 30, -1.0) == 30
    assert f(24, 30, -1.0) == 30
    assert f(6, 30, -0.05) == 7
    assert f(6, 30, 1.0) == 6
    assert f(7, 30, 1.0) == 6
    assert f(30, 30, -5.0) == 30
    assert f(30, 30, 5.0) == 10
    assert f(0, 30, 1.0) == 0
