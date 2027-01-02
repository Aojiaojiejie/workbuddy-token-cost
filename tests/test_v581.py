"""V5.8.1：消费口径切换、任务明细同步与每百积分模型切换。"""
from __future__ import annotations

import json
import os
from datetime import timedelta

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import (  # noqa: E402
    _build_root, _ctx, _opts, _today, _ts, _usage, _write, wait_until,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


WB_TOKENS = 1_650_000
WB_PROMPT = 1_500_000
WB_HIT = 700_000
API_TOKENS = 1_140_000
API_PROMPT = 1_100_000
API_HIT = 550_000
RECENT_MODELS = {"deepseek-flash", "glm-5.3-flash", "hy4.1-flash", "qwen4-35b-a3b"}


def _build_scope_root(root, with_old: bool = False) -> None:
    """五个独立会话：平台已定价/未定价、自付已定价/未定价、本地部署。"""
    root.mkdir(parents=True, exist_ok=True)
    endpoints = [
        {"id": "qwen4-35b-a3b", "name": "qwen4", "url": "http://127.0.0.1:18180"},
        {"id": "glm-5.3-flash", "name": "GLM", "url": "https://api.example.com"},
        {"id": "hy4.1-flash-free", "name": "Hy", "url": "https://api.example.com"},
        {"id": "kimi-k3.2-flash", "name": "Kimi", "url": "https://api.example.com"},
    ]
    (root / "models.json").write_text(json.dumps(endpoints), encoding="utf-8")
    today = _today()
    ts = _ts(today, 10, 0)
    _write(root, "platform_priced", [
        {"type": "ai-title", "content": "平台已定价任务"},
        _usage(ts, "p1", "deepseek-v4.1-flash", 1_000_000, 600_000, 100_000, credit=10),
    ])
    _write(root, "platform_unpriced", [
        {"type": "ai-title", "content": "平台未定价任务"},
        _usage(ts, "p2", "hy4.1-flash-free", 500_000, 100_000, 50_000, credit=4),
    ])
    _write(root, "api_priced", [
        {"type": "ai-title", "content": "自付已定价任务"},
        # 旧日志即使带 credit，自付/本地也不得计入积分。
        _usage(ts, "a1", "glm-5.3-flash", 800_000, 400_000, 20_000, credit=99,
               request_model_id="custom-local:glm-5.3-flash"),
    ])
    _write(root, "api_unpriced", [
        {"type": "ai-title", "content": "自付未定价任务"},
        _usage(ts, "a2", "hy4.1-flash-free", 300_000, 150_000, 20_000, credit=7,
               request_model_id="custom-local:hy4.1-flash-free"),
    ])
    _write(root, "local_job", [
        {"type": "ai-title", "content": "本地部署任务"},
        _usage(ts, "l1", "qwen4-35b-a3b-custom", 222_000, 100_000, 10_000, credit=77,
               request_model_id="custom-local:qwen4-35b-a3b"),
    ])
    if with_old:
        old_ts = _ts(today - timedelta(days=20), 10, 0)
        _write(root, "old_api", [
            {"type": "ai-title", "content": "二十天前的自付任务"},
            _usage(old_ts, "old1", "kimi-k3.2-flash", 50_000, 20_000, 5_000,
                   request_model_id="custom-local:kimi-k3.2-flash"),
        ])


def test_core_scoped_usage_covers_priced_unpriced_api_and_local(tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root)
    snap = core.collect(_ctx(root))
    total = snap.total
    assert total["wb_requests"] == 2
    assert total["wb_prompt"] == WB_PROMPT
    assert total["wb_hit"] == WB_HIT
    assert total["wb_total"] == WB_TOKENS
    assert total["wb_credit"] == pytest.approx(14.0)
    assert total["cost_wb"] > 0
    assert total["api_requests"] == 2
    assert total["api_prompt"] == API_PROMPT
    assert total["api_hit"] == API_HIT
    assert total["api_total"] == API_TOKENS
    assert total["api_credit"] == 0
    assert total["cost_api"] > 0
    assert total["tokens_local"] == 232_000
    # 自付 99/7 积分、本地 77 积分只是旧日志残留，不可污染平台积分。
    assert total["wb_credit"] == pytest.approx(14.0)

    hy_days = snap.model_daily_total["hy4.1-flash"]
    hy = gui_app.sum_model_buckets(hy_days, list(hy_days))
    assert hy["wb_requests"] == 1 and hy["api_requests"] == 1
    assert hy["wb_credit"] == pytest.approx(4.0) and hy["api_credit"] == 0
    assert sum((b["wb_models"] for b in hy_days.values()), core.Counter()) == {"hy4.1-flash-free": 1}
    assert sum((b["api_models"] for b in hy_days.values()), core.Counter()) == {"hy4.1-flash-free": 1}
    assert hy["api_total"] == 320_000

    glm_days = snap.model_daily_total["glm-5.3-flash"]
    glm = gui_app.sum_model_buckets(glm_days, list(glm_days))
    assert glm["wb_requests"] == 0 and glm["api_requests"] == 1
    assert glm["wb_credit"] == 0 and glm["api_credit"] == 0
    assert glm["cost_wb"] == 0 and glm["cost_api"] > 0

    flash_days = snap.model_daily_total["deepseek-flash"]
    flash = gui_app.sum_model_buckets(flash_days, list(flash_days))
    assert flash["wb_requests"] == 1 and flash["wb_credit"] == pytest.approx(10.0)
    assert flash["api_requests"] == 0

    local_days = snap.model_daily_total["qwen4-35b-a3b"]
    local = gui_app.sum_model_buckets(local_days, list(local_days))
    assert local["wb_requests"] == 0 and local["api_requests"] == 0
    assert local["tokens_local"] == 232_000 and local["cost_wb"] == local["cost_api"] == 0


def _assert_kpi(win, requests, prompt, hit, tokens, money):
    assert gui_app.fmt_int(requests) in win.kpi_req.value.text()
    assert gui_app.fmt_tokens(tokens) in win.kpi_tokens.value.text()
    assert gui_app.fmt_tokens(prompt) in win.kpi_tokens.sub.toolTip()
    assert f"{100 * hit / prompt:.2f}%" in win.kpi_hit.value.text()
    assert gui_app.fmt_money(money) in win.kpi_cost.value.text()


def test_gui_scope_switches_kpi_tasks_efficiency_and_model_switch(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root, with_old=True)
    win = gui_app.MainWindow(_opts(root))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        qapp.processEvents()
        snap = win.last_snap
        assert win.cost_scope == "all"
        assert "二十天前的自付任务" not in {r["title"] for r in win.rows}
        total_map, _, keys, _ = win._range_source(snap)
        raw = gui_app.sum_buckets(total_map, keys)
        # 全部调用口径含未定价/本地记录：请求、Token、命中率取 all_*，费用取已计价 cost
        _assert_kpi(win, raw["all_requests"], raw["all_prompt"], raw["all_hit"],
                    raw["all_tokens"], raw["cost"])
        # 全口径只显示平台积分，即使自付/本地日志里残留了 credit。
        assert win.rows
        assert sum(r["credit"] for r in win.rows) == pytest.approx(14.0)

        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "wb"
        _assert_kpi(win, 2, WB_PROMPT, WB_HIT, WB_TOKENS, raw["cost_wb"])
        assert "14.0" in win.kpi_credit.value.text()
        assert "另" not in win.kpi_req.sub.toolTip()
        titles = {r["title"] for r in win.view_rows}
        assert titles == {"平台已定价任务", "平台未定价任务"}
        assert {r["sid"] for r in win.view_rows} == {"platform_priced", "platform_unpriced"}
        wb_by_sid = {r["sid"]: r for r in win.view_rows}
        assert wb_by_sid["platform_unpriced"]["credit"] == pytest.approx(4.0)
        assert wb_by_sid["platform_unpriced"]["priced_requests"] == 0
        assert wb_by_sid["platform_unpriced"]["cost"] == 0
        assert wb_by_sid["platform_unpriced"]["all_models"] == {"hy4.1-flash-free": 1}
        assert wb_by_sid["platform_priced"]["credit"] == pytest.approx(10.0)
        idx_unpriced = next(i for i in range(win.table.rowCount())
                            if win.table.item(i, 1).text() == "平台未定价任务")
        assert win.table.item(idx_unpriced, 10).text() == "4.0"
        assert win.table.item(idx_unpriced, 11).text() == "未定价"

        models = win._efficiency_models()
        # 仅平台口径下只轮换有平台调用且有平台积分的模型（glm 仅自付、qwen 仅本地，均排除）
        assert models == ["deepseek-flash", "hy4.1-flash"]
        assert win.eff_model == "deepseek-flash"
        # 首模型：平台已定价，tokens 与平台金额都按 100 积分折算。
        flash, _ = win._efficiency_agg("deepseek-flash")
        wb_usage = gui_app.scoped_usage(flash, "wb")
        assert win.kpi_eff.tok.text() == gui_app.fmt_tokens(
            wb_usage["total"] / wb_usage["credit"] * 100)
        assert win.kpi_eff.money.text() == gui_app.fmt_money(
            flash["cost_wb"] / wb_usage["credit"] * 100)
        assert win.kpi_eff.model_btn.isEnabled()
        assert "flash" in win.kpi_eff.model_btn.text()

        seen = []
        for _ in range(len(models)):
            model = win._efficiency_model()
            seen.append(model)
            agg, _ = win._efficiency_agg(model)
            usage = gui_app.scoped_usage(agg, "wb")
            assert model in win.kpi_eff.model_btn.toolTip()
            assert usage["credit"] > 0
            assert win.kpi_eff.tok.text() == gui_app.fmt_tokens(
                usage["total"] / usage["credit"] * 100)
            if agg["cost_wb"] > 0:
                assert win.kpi_eff.money.text() == gui_app.fmt_money(
                    agg["cost_wb"] / usage["credit"] * 100)
            else:
                assert win.kpi_eff.money.text() == "—"
            win.kpi_eff.model_btn.click()
            qapp.processEvents()
        assert seen == ["deepseek-flash", "hy4.1-flash"]
        # 平台未定价 hy4.1-flash 有 4 积分：tokens 可折算，金额为「—」。
        win.eff_model = "hy4.1-flash"
        win._refresh_all()
        qapp.processEvents()
        hy_agg, _ = win._efficiency_agg("hy4.1-flash")
        hy_usage = gui_app.scoped_usage(hy_agg, "wb")
        assert hy_usage["credit"] == pytest.approx(4.0)
        assert win.kpi_eff.tok.text() == gui_app.fmt_tokens(
            hy_usage["total"] / 4 * 100)
        assert win.kpi_eff.money.text() == "—"
        # 自付/本地模型无平台积分，不得进入每百积分轮换列表
        assert "glm-5.3-flash" not in models and "qwen4-35b-a3b" not in models

        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "api"
        _assert_kpi(win, 2, API_PROMPT, API_HIT, API_TOKENS, raw["cost_api"])
        assert "—" in win.kpi_credit.value.text()
        assert "自付 API 不消耗积分" in win.kpi_credit.sub.toolTip()
        assert win.kpi_eff.tok.text() == "—" and win.kpi_eff.money.text() == "—"
        assert not win.kpi_eff.model_btn.isEnabled()
        assert "不消耗积分" in win.kpi_eff.model_btn.toolTip()
        titles = {r["title"] for r in win.view_rows}
        assert titles == {"自付已定价任务", "自付未定价任务"}
        assert {r["sid"] for r in win.view_rows} == {"api_priced", "api_unpriced"}
        api_by_sid = {r["sid"]: r for r in win.view_rows}
        for row in api_by_sid.values():
            assert row["credit"] == 0 and row["credit_records"] == 0
            assert row["cost"] == pytest.approx(row["cost_api"])
        assert api_by_sid["api_unpriced"]["priced_requests"] == 0
        assert api_by_sid["api_unpriced"]["all_models"] == {"hy4.1-flash-free": 1}
        assert api_by_sid["api_priced"]["cost_api"] > 0
        api_total_cost = sum(row["cost"] for row in win.view_rows)
        assert api_total_cost == pytest.approx(raw["cost_api"])
        for i in range(win.table.rowCount()):
            assert win.table.item(i, 10).text() == "—"
        idx_api = next(i for i in range(win.table.rowCount())
                       if win.table.item(i, 1).text() == "自付已定价任务")
        assert win.table.item(idx_api, 11).text() == f"{api_by_sid['api_priced']['cost_api']:.4f}"
        idx_free = next(i for i in range(win.table.rowCount())
                        if win.table.item(i, 1).text() == "自付未定价任务")
        assert win.table.item(idx_free, 11).text() == "未定价"

        # 详情窗口继承主看板口径：自付未定价任务保留真实用量，但不得显示 0.0000 或积分。
        win.open_detail(api_by_sid["api_unpriced"])
        qapp.processEvents()
        detail_free = win.details["api_unpriced"]
        assert "1" in detail_free.k_req.value.text()
        assert gui_app.fmt_tokens(320_000) in detail_free.k_tokens.value.text()
        assert gui_app.fmt_money(0) in detail_free.k_cost.value.text()
        assert "—" in detail_free.k_credit.value.text()
        assert detail_free.tbl.rowCount() == 1
        assert detail_free.tbl.item(0, 1).text() == "1"
        assert detail_free.tbl.item(0, 4).text() == gui_app.fmt_tokens(320_000)
        assert detail_free.tbl.item(0, 5).text() == "—"
        assert detail_free.tbl.item(0, 6).text() == "未定价"
        win.open_detail(api_by_sid["api_priced"])
        qapp.processEvents()
        detail_priced = win.details["api_priced"]
        assert "1" in detail_priced.k_req.value.text()
        assert detail_priced.tbl.item(0, 6).text() == f"{api_by_sid['api_priced']['cost_api']:.4f}"
        win.details.pop("api_priced").close()
        win.details.pop("api_unpriced").close()

        # 再切回全部：任务数据、积分、每百积分恢复，不残留自付口径。
        win.toggle_cost_scope()
        qapp.processEvents()
        assert win.cost_scope == "all"
        assert "本地部署任务" in {r["title"] for r in win.view_rows}
        assert sum(r["credit"] for r in win.view_rows) == pytest.approx(14.0)
        win.eff_model = "deepseek-flash"
        win._refresh_all()
        qapp.processEvents()
        assert win.kpi_eff.tok.text() != "—"
    finally:
        win.close()
        qapp.processEvents()


def test_model_view_scope_keeps_unpriced_labels_and_range_counts(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_scope_root(root, with_old=True)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("7d")
        win.model_box.setCurrentText("hy4.1-flash")
        qapp.processEvents()
        assert {r["sid"] for r in win.view_rows} == {"platform_unpriced", "api_unpriced"}
        for scope, tokens, credit, sid in (("wb", 550_000, 4.0, "platform_unpriced"),
                                           ("api", 320_000, 0.0, "api_unpriced")):
            win.cost_scope = scope
            win.scope_btn.setText(gui_app.SCOPE_LABELS[scope])
            win._refresh_all()
            qapp.processEvents()
            assert {r["sid"] for r in win.view_rows} == {sid}
            row = win.view_rows[0]
            assert row["total"] == tokens and row["credit"] == pytest.approx(credit)
            assert row["priced_requests"] == 0
            assert row["unpriced"] == {"hy4.1-flash-free": 1}
            assert win.table.item(0, 11).text() == "未定价"
        # 切回全部模型 + 仅平台：已定价任务只展示 7 天内的模型计数，不携带二十天前数据。
        win.cost_scope = "wb"
        win.scope_btn.setText(gui_app.SCOPE_LABELS["wb"])
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        qapp.processEvents()
        assert win._efficiency_models() == ["deepseek-flash", "hy4.1-flash"]
        assert "kimi-k3.2-flash" not in win._efficiency_models()
        wb_by_sid = {r["sid"]: r for r in win.view_rows}
        assert all("kimi-k3.2-flash" not in r["all_models"] for r in win.view_rows)
        # 切到「今天」（小时桶）：同样只汇总当天，且 scoped 模型映射随区间重算。
        win.on_range_changed("today")
        qapp.processEvents()
        wb_hourly = {r["sid"]: r for r in win.view_rows}
        assert set(wb_hourly) == set(wb_by_sid)
        assert wb_hourly["platform_priced"]["all_models"] == {"deepseek-v4.1-flash": 1}
        assert sum(r["credit"] for r in win.view_rows) == pytest.approx(14.0)
        total_map, _, keys, _ = win._range_source(win.last_snap)
        raw_today = gui_app.sum_buckets(total_map, keys)
        _assert_kpi(win, 2, WB_PROMPT, WB_HIT, WB_TOKENS, raw_today["cost_wb"])
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- 选中态缩放
class _Pointer:
    def __init__(self, x, button=None, buttons=None):
        from PySide6.QtCore import QPointF, Qt
        self._x = x
        self._button = Qt.LeftButton if button is None else button
        self._buttons = Qt.NoButton if buttons is None else buttons
        self._pos = QPointF(x, 80.0)
        self.accepted = False

    def button(self):
        return self._button

    def buttons(self):
        return self._buttons

    def position(self):
        return self._pos

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


class _Wheel:
    def __init__(self, x, dy=120):
        from PySide6.QtCore import QPoint, QPointF
        self._x, self._dy = x, dy
        self._pos = QPointF(x, 80.0)
        self._delta = QPoint(0, dy)
        self.accepted = None

    def position(self):
        return self._pos

    def angleDelta(self):
        return self._delta

    def accept(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


def _click_chart(chart, x):
    chart.mousePressEvent(_Pointer(x))
    chart.mouseReleaseEvent(_Pointer(x, buttons=0))


def _assert_wheel_stays_in_range(chart, n, qapp):
    plot = chart._plot
    assert plot.width() > 20
    xs = [plot.left() - 240, plot.left(), plot.center().x(), plot.right() + 240]
    chart.reset_zoom()
    for x in xs:
        for dy in (120, 120, 120, -120, -120, 600, -600, 2400, -2400, 120):
            chart.wheelEvent(_Wheel(x, dy))
            lo, hi = chart.visible_range()
            count = hi - lo + 1
            assert 0 <= lo <= hi < n
            assert min(n, 6) <= count <= n
            if chart.zoom_state() is not None:
                assert count < n
        chart.reset_zoom()
        assert chart.visible_range() == (0, n - 1)
        assert chart.zoom_state() is None
    return chart


def test_main_chart_click_toggle_zoom_and_bounds(qapp):
    """主图：选中→滚轮缩放；拖动不误取消；再次点击取消、复位并释放滚轮。"""
    n = 24
    labels = [f"12/{i + 1:02d}" for i in range(n)]
    tips = [f"2026-12-{i + 1:02d} · 测试" for i in range(n)]
    values = [float(i % 5 + 1) for i in range(n)]
    chart = gui_app.MultiLineChart()
    chart.resize(720, 260)
    chart.set_data(labels, tips, [{"name": "flash", "color": gui_app.BLUE, "values": values}])
    modes = []
    chart.zoomModeChanged.connect(modes.append)
    idle = chart.grab().toImage()
    mid = chart._plot.center().x()

    w = _Wheel(mid, 120)
    chart.wheelEvent(w)
    assert w.accepted is False and not chart._armed and chart.zoom_state() is None

    _click_chart(chart, mid)
    assert chart._armed and modes == [True]
    selected = chart.grab().toImage()
    assert selected != idle
    w = _Wheel(mid, 120)
    chart.wheelEvent(w)
    assert w.accepted is True
    z = chart.zoom_state()
    assert z is not None and chart.visible_range() != (0, n - 1)
    for _ in range(12):
        chart.wheelEvent(_Wheel(mid, 120))
    lo, hi = chart.visible_range()
    assert hi - lo + 1 == 6

    _assert_wheel_stays_in_range(chart, n, qapp)
    assert chart._armed
    # 选中后按住拖动是平移，不应被当成第二次点击取消。
    chart.zoom_at(mid, 4.0)
    qapp.processEvents()
    chart.grab()
    lo0, hi0 = chart.visible_range()
    p0 = chart._plot.left() + chart._plot.width() * 0.75
    chart.mousePressEvent(_Pointer(p0))
    chart.mouseMoveEvent(_Pointer(p0 + 220, buttons=Qt.LeftButton))
    lo1, hi1 = chart.visible_range()
    assert lo1 < lo0 and hi1 - lo1 == hi0 - lo0
    assert chart._armed
    chart.mouseReleaseEvent(_Pointer(p0 + 220, buttons=0))
    assert chart._armed and chart._pending_disarm is False

    # 再次单击（不拖动）：取消选中，恢复全量，滚轮不再被消费。
    _click_chart(chart, chart._plot.center().x())
    assert not chart._armed and modes == [True, False]
    assert chart.zoom_state() is None and chart.visible_range() == (0, n - 1)
    released = chart.grab().toImage()
    assert released != selected
    w = _Wheel(mid, -120)
    chart.wheelEvent(w)
    assert w.accepted is False and chart.visible_range() == (0, n - 1)

    # 再次点选可重新进入；双击复位但保持选中，便于继续缩放。
    _click_chart(chart, mid)
    chart.wheelEvent(_Wheel(mid, 120))
    assert chart.zoom_state() is not None
    chart.mouseDoubleClickEvent(_Pointer(mid))
    assert chart._armed and chart.zoom_state() is None
    assert chart.visible_range() == (0, n - 1)


@pytest.mark.parametrize("style", ["bar", "area"])
def test_timeseries_opt_in_click_toggle_zoom(qapp, style):
    """每日积分/金额同款时间序列图：按需开启；再点取消释放滚轮；窗口不越界。"""
    from PySide6.QtCore import Qt
    n = 24
    points = [{"label": f"12/{i + 1:02d}", "tip": f"2026-12-{i + 1:02d}", "value": float(i % 5 + 1)}
              for i in range(n)]
    plain = gui_app.TimeSeriesChart(gui_app.ORANGE, style)
    plain.resize(480, 160)
    plain.set_data(points)
    plain.grab()
    _click_chart(plain, 200)
    assert not plain._zoomable and not plain._armed and plain.zoom_state() is None
    w = _Wheel(200, 120)
    plain.wheelEvent(w)
    assert w.accepted is False

    chart = gui_app.TimeSeriesChart(gui_app.VIOLET, style, zoomable=True)
    chart.resize(480, 160)
    modes = []
    chart.zoomModeChanged.connect(modes.append)
    chart.set_data(points, tip_fmt=lambda v: f"{v:,.1f} 积分")
    idle = chart.grab().toImage()
    mid = chart._plot.center().x()
    assert chart.visible_range() == (0, n - 1)
    w = _Wheel(mid, 120)
    chart.wheelEvent(w)
    assert w.accepted is False and chart.zoom_state() is None

    _click_chart(chart, mid)
    assert chart._armed and modes == [True]
    selected = chart.grab().toImage()
    assert selected != idle
    w = _Wheel(mid, 120)
    chart.wheelEvent(w)
    assert w.accepted is True
    z = chart.zoom_state()
    lo, hi = chart.visible_range()
    assert z == (points[lo]["tip"], points[hi]["tip"]) and 0 < lo <= hi < n - 1
    for _ in range(12):
        chart.wheelEvent(_Wheel(mid, 120))
    lo, hi = chart.visible_range()
    assert hi - lo + 1 == 6

    _assert_wheel_stays_in_range(chart, n, qapp)
    assert chart._armed
    # 快照刷新：日期不变时保持选中和缩放窗口；数据重新计算后仍可取消。
    z = chart.zoom_state()
    chart.set_data([dict(p, value=p["value"] * 2) for p in points])
    assert chart._armed and chart.zoom_state() == z
    chart.grab()
    # 悬停仍对应缩放后的实际数据点，不因全局索引错位。
    chart.mouseMoveEvent(_Pointer(chart._plot.center().x(), buttons=0))
    lo, hi = chart.visible_range()
    assert lo <= chart._hover <= hi

    # 拖动平移，不误取消。
    chart.zoom_at(chart._plot.left() + chart._plot.width() * 0.65, 4.0)
    qapp.processEvents()
    chart.grab()
    lo0, hi0 = chart.visible_range()
    p0 = chart._plot.left() + chart._plot.width() * 0.75
    chart.mousePressEvent(_Pointer(p0))
    chart.mouseMoveEvent(_Pointer(p0 + 180, buttons=Qt.LeftButton))
    lo1, hi1 = chart.visible_range()
    assert lo1 < lo0 and hi1 - lo1 == hi0 - lo0 and chart._armed
    chart.mouseReleaseEvent(_Pointer(p0 + 180, buttons=0))
    assert chart._armed and chart._pending_disarm is False

    _click_chart(chart, chart._plot.center().x())
    assert not chart._armed and modes == [True, False]
    assert chart.zoom_state() is None and chart.visible_range() == (0, n - 1)
    released = chart.grab().toImage()
    assert released != selected
    w = _Wheel(mid, -120)
    chart.wheelEvent(w)
    assert w.accepted is False and chart.visible_range() == (0, n - 1)


def test_price_window_zoom_border_and_bottom_charts_sync(qapp, tmp_path):
    """价格窗口三图共用「滚轮切换时间范围」：点选高亮、向上缩小范围、再次点击取消并释放滚轮。"""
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
        assert not pw.grab().isNull()
        cases = [(pw.main_chart, "heroCard"), (pw.credit_chart, "card"),
                 (pw.cost_chart, "card")]
        for chart, obj_name in cases:
            pw._on_range_zoom_reset()
            pw._refresh()
            qapp.processEvents()
            for c in (pw.main_chart, pw.credit_chart, pw.cost_chart):
                c.set_zoom_armed(False)
            card = chart.parentWidget()
            assert card.objectName() == obj_name
            assert card.property("zoomSelected") is False
            start0, end0 = pw._current_window(pw.snap)
            days0 = (end0 - start0).days + 1
            assert days0 >= 7
            modes = []
            chart.zoomModeChanged.connect(modes.append)
            idle_img = card.grab().toImage()
            x = chart._plot.left() + chart._plot.width() * 0.65
            w = _Wheel(x, 120)
            chart.wheelEvent(w)
            assert w.accepted is False and chart.zoom_state() is None
            _click_chart(chart, x)
            qapp.processEvents()
            assert chart._armed and modes == [True]
            assert card.property("zoomSelected") is True
            active_img = card.grab().toImage()
            assert active_img != idle_img
            w = _Wheel(x, 120)
            chart.wheelEvent(w)
            assert w.accepted is True
            start1, end1 = pw._current_window(pw.snap)
            days1 = (end1 - start1).days + 1
            # 滚轮向上切到更小时间范围（不是图内切片缩放），选中态保持
            assert days1 < days0 and chart._armed
            assert chart.zoom_state() is None
            assert pw.range_key == "custom"
            # 快照重算不丢当前时间范围与选中态。
            pw._refresh()
            qapp.processEvents()
            assert chart._armed and pw._current_window(pw.snap) == (start1, end1)
            assert card.property("zoomSelected") is True
            # 点回选中图取消：边框恢复原样、滚轮放行，时间范围保持不变。
            _click_chart(chart, chart._plot.center().x())
            qapp.processEvents()
            assert not chart._armed and modes == [True, False]
            assert pw._current_window(pw.snap) == (start1, end1)
            assert card.property("zoomSelected") is False
            restored_img = card.grab().toImage()
            assert restored_img != active_img
            w = _Wheel(x, -120)
            chart.wheelEvent(w)
            assert w.accepted is False and chart.zoom_state() is None
        # 有效点过少时趋势无效：自动关闭、禁用并解释原因（全量数据≥4 时应可用）。
        assert pw.trend_btn.isEnabled()
        pw.apply_custom_range(info["d1"] - timedelta(days=1), info["d1"])
        qapp.processEvents()
        assert not pw.trend_btn.isEnabled() and not pw.trend_btn.isChecked()
        assert "不足 4" in pw.trend_btn.toolTip()
        assert pw.main_chart._trend == []
        pw.reject()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()
