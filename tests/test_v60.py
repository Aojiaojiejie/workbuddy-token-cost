"""V6.0.0 回归：近 24 小时分时子窗口（分钟级 + 打开即冻结）、头像设置面板、下拉弹层与两行工具栏。

数据全部为合成记录，时间锚点由 monkeypatch 固定到当前整分钟（不依赖测试运行时刻）；
每个 5 分钟区间的真值通过「只保留该区间记录的独立数据目录重新 collect」得到，不调用 GUI 切片函数。
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import _usage, _write, wait_until  # noqa: E402

ACCT_A = "11111111-1111-4111-8111-111111111111"
ACCT_B = "22222222-2222-4222-8222-222222222222"
_REAL_WINDOW24_BOUNDS = core.window24_bounds_ms
NICK_A = "186****9156"
MODELS_JSON = [
    {"id": "qwen4-35b-a3b", "name": "qwen4", "vendor": "Custom",
     "url": "http://127.0.0.1:18180"},
    {"id": "deepseek-flash", "name": "DeepSeek", "vendor": "DeepSeek",
     "url": "https://api.deepseek.com"},
]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


def _settle(qapp, n: int = 8) -> None:
    for _ in range(n):
        qapp.processEvents()


def _opts60(root, rng="7d", account=""):
    return SimpleNamespace(root=str(root), title="", interval=3600.0, offline=True,
                           topmost=False, detail="", range=rng, since="", until="",
                           metric="cost", account=account, shot="", shot_detail="",
                           shot_price="", shot_report="", shot_24h="", shot_settings="")


def _ctx_of(root, **over):
    args = core.build_parser().parse_args(
        ["--root", str(root), "--once", "--offline", "--no-pause", "--top", "0"])
    for k, v in over.items():
        setattr(args, k, v)
    book, src, pt = core.load_price_book(use_cache=False)
    meta, note = core.load_session_meta(root / "workbuddy.db")
    return core.Context(
        args=args, root=root, price_book=book, price_source=src, price_time=pt,
        meta=meta, meta_note=note, active_ids=core.load_active_ids(root / "sessions"),
        excluded_active=set(), since=None, until=None, holidays=set(),
        endpoints=core.load_model_endpoints(root))


def _make_win(qapp, root, rng="7d", account=""):
    win = gui_app.MainWindow(_opts60(root, rng, account))
    assert wait_until(qapp, lambda: win.last_snap is not None, 8.0), "首轮扫描超时"
    qapp.processEvents()
    return win


def _ts_floor_minute(dt: datetime) -> datetime:
    return dt.replace(second=0, microsecond=0)


def _kpi_text(card) -> str:
    return card.value.text() + " | " + card.sub.text()


# ---------------------------------------------------------------- 合成数据（锚定窗口）
def _write_entries(root, entries):
    """把 entries 写成主会话 jsonl + 子 agent jsonl（道具/子 agent 归属与 GUI 约定一致）。"""
    by_sid: dict[str, list] = {}
    subs: dict[tuple[str, str], list] = {}
    for e in entries:
        if e.get("sub"):
            subs.setdefault((e["sid"], e["sub"]), []).append(e)
        else:
            by_sid.setdefault(e["sid"], []).append(e)
    for sid, items in by_sid.items():
        title = "账号A 任务" if sid == "sa" else "账号B 任务"
        rows = [{"type": "ai-title", "content": title}]
        for e in items:
            rows.append(_usage(e["ts"], e["mid"], e["model"], e["prompt"], e["hit"], e["out"],
                               credit=e["credit"], request_model_id=e["rmid"]))
        _write(root, sid, rows)
    for (sid, sub_id), items in subs.items():
        folder = root / "projects" / "p" / sid / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"role": "user", "content": [{"text": '<team summary="Grid for demo">'}],
                 "timestamp": items[0]["ts"]}]
        for e in items:
            rows.append(_usage(e["ts"], e["mid"], e["model"], e["prompt"], e["hit"], e["out"],
                               credit=e["credit"], request_model_id=e["rmid"]))
        (folder / f"agent-{sub_id}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def _build_window_root(root, anchor: datetime):
    """以 anchor（整分钟）为窗口终点构造记录：窗口内多槽位 + 边界 + 窗口外 + 子 agent + 两个账号。

    返回 (entries, start_ms, end_ms, bucket_ms)，entries 供逐区间真值重算。
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps(MODELS_JSON), encoding="utf-8")
    end = int(anchor.timestamp() * 1000)
    start = end - core.WINDOW24_SPAN_MS
    b = core.WINDOW24_BUCKET_MS
    entries: list[dict] = []

    def put(ts, mid, model, prompt, hit, out, credit=None, rmid="", sid="sa", sub=""):
        entries.append({"ts": ts, "sid": sid, "mid": mid, "model": model,
                        "prompt": prompt, "hit": hit, "out": out,
                        "credit": credit, "rmid": rmid, "sub": sub})

    # 槽位 263（anchor-2h05m 起）：同一 5 分钟区间两笔
    put(end - 125 * 60_000, "a1", "deepseek-v4.1-flash", 1_000_000, 400_000, 10_000, credit=5)
    put(end - 125 * 60_000 + 30_000, "a2", "deepseek-v4.1-flash", 500_000, 100_000, 5_000, credit=2)
    # 槽位 287（最后 5 分钟，anchor-3min）
    put(end - 3 * 60_000, "a3", "deepseek-v4.1-flash", 300_000, 0, 3_000, credit=1)
    # 槽位 0（恰在窗口左边界）
    put(start, "a4", "deepseek-v4.1-flash", 200_000, 0, 2_000, credit=1)
    # 槽位 100（anchor-16h40m）：GLM
    put(end - (288 - 100) * b, "a5", "glm-5.3-flash", 400_000, 100_000, 8_000, credit=4)
    # 槽位 200：未定价模型
    put(end - (288 - 200) * b, "a6", "hy4.1-flash-free", 100_000, 0, 1_000, credit=3)
    # 账号 B：槽位 287 自付 API + 槽位 285 本地部署
    put(end - 4 * 60_000, "b1", "deepseek-v4.1-flash", 600_000, 200_000, 6_000, credit=6,
        rmid="custom-local:deepseek-flash", sid="sb")
    put(end - 10 * 60_000, "b2", "qwen4-35b-a3b-custom", 500_000, 0, 0,
        rmid="custom-local:qwen4-35b-a3b", sid="sb")
    # 窗口外：早 1 分钟与恰好等于 end（左闭右开，均不计入）
    put(start - 1, "old1", "deepseek-v4.1-flash", 900_000, 0, 900_000, credit=99)
    put(end, "edge_end", "deepseek-v4.1-flash", 800_000, 0, 800_000, credit=88)

    # 子 agent（挂在 sa 下）：槽位 263 与 287 各一笔
    put(end - 124 * 60_000, "sub1", "deepseek-v4.1-flash", 200_000, 0, 2_000, credit=1, sub="sub1")
    put(end -2 * 60_000, "sub2", "deepseek-v4.1-flash", 100_000, 0, 1_000, credit=1, sub="sub1")
    _write_entries(root, entries)

    # 账户归属 + 标题
    import sqlite3
    db = sqlite3.connect(root / "workbuddy.db")
    db.execute("create table sessions (id text, title text, custom_title text, model text,"
               " status text, created_at int, updated_at int, user_id text)")
    db.executemany("insert into sessions values (?,?,'','','',0,0,?)", [
        ("sa", "账号A 任务", ACCT_A), ("sb", "账号B 任务", ACCT_B)])
    db.commit()
    db.close()
    skel = root / "storage" / "skeleton"
    skel.mkdir(parents=True, exist_ok=True)
    (skel / "account-snapshot.json").write_text(json.dumps({
        "primary": {"version": 1, "uid": ACCT_A, "nickname": NICK_A,
                    "editionType": "free", "isPro": False}}, ensure_ascii=False), encoding="utf-8")
    return entries, start, end, b


def _truth_entries(tmp_path, entries, lo_ms, hi_ms, *, account="", model_filter="",
                   all_models=False, peak="auto"):
    """把落在 [lo_ms, hi_ms) 的记录写进全新数据目录并正常 collect，返回真值快照。"""
    d = tmp_path / f"truth_{lo_ms}_{hi_ms}_{account}_{model_filter}_{all_models}_{peak}".replace(":", "")
    d.mkdir(parents=True, exist_ok=True)
    (d / "models.json").write_text(json.dumps(MODELS_JSON), encoding="utf-8")
    if (d / "projects").exists():
        import shutil
        shutil.rmtree(d / "projects")
    _write_entries(d, [e for e in entries if lo_ms <= e["ts"] < hi_ms])
    import sqlite3
    db = sqlite3.connect(d / "workbuddy.db")
    db.execute("create table if not exists sessions (id text, title text, custom_title text,"
               " model text, status text, created_at int, updated_at int, user_id text)")
    db.execute("delete from sessions")
    db.executemany("insert into sessions values (?,?,'','','',0,0,?)",
                   [("sa", "账号A 任务", ACCT_A), ("sb", "账号B 任务", ACCT_B)])
    db.commit()
    db.close()
    ctx = _ctx_of(d, model_filter=model_filter, all_models=all_models, peak=peak)
    snap = core.collect(ctx)
    return core.project_account_snapshot(snap, account)


# ---------------------------------------------------------------- 核心：细粒度窗口采集
def test_window24_bounds_are_minute_aligned_and_cover_288_buckets():
    now = datetime(2026, 12, 26, 17, 33, 47, 123456, tzinfo=core.CN_TZ)
    start, end, bucket = core.window24_bounds_ms(now)
    assert end - start == core.WINDOW24_SPAN_MS == 24 * 3600 * 1000
    assert bucket == 5 * 60 * 1000
    assert (end - start) // bucket == 288
    end_dt = datetime.fromtimestamp(end / 1000, core.CN_TZ)
    assert (end_dt.hour, end_dt.minute, end_dt.second, end_dt.microsecond) == (17, 33, 0, 0)


def test_fine_collect_slots_boundaries_and_projection(tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    entries, start, end, b = _build_window_root(root, anchor)
    ctx = _ctx_of(root, model_filter="", all_models=False, peak="auto")
    ctx = core.Context(**{**ctx.__dict__, "hour_start_ms": start, "hour_end_ms": end,
                          "slot_bucket_ms": b, "slot_origin_ms": start})
    snap = core.collect(ctx)
    assert (snap.window_start_ms, snap.window_end_ms, snap.slot_bucket_ms, snap.slot_origin_ms) == (
        start, end, b, start)
    # 窗口外的 old1 / edge_end 不计入；记录数 = 窗口内主会话 8 条 + 子 agent 2 条
    assert snap.usage_records == 10
    flat = gui_app.window_flat_slots(snap.hourly_total_by_day)
    assert set(flat) == {0, 100, 200, 263, 286, 287}
    assert flat[263]["all_requests"] == 3          # a1 + a2 + 子 agent sub1 同一 5 分钟区间
    assert flat[287]["all_requests"] == 3          # a3 + sub2(sa) + b1(sb) 相同末尾区间
    # 账号投影：A 只含 sa 会话（含子 agent 计入 sa 行？子 agent 是独立用量但计入父会话行）
    proj_a = core.project_account_snapshot(snap, ACCT_A)
    assert {r["sid"] for r in proj_a.rows} == {"sa"}
    assert (proj_a.window_start_ms, proj_a.window_end_ms, proj_a.slot_bucket_ms) == (start, end, b)
    proj_b = core.project_account_snapshot(snap, ACCT_B)
    assert {r["sid"] for r in proj_b.rows} == {"sb"}
    fb = gui_app.window_flat_slots(proj_b.hourly_total_by_day)
    assert set(fb) == {286, 287}
    # 窗口内合计 = 逐区间真值之和
    total_all = _truth_entries(tmp_path, entries, start, end)
    assert sum(int(x["all_requests"]) for x in flat.values()) == total_all.total["all_requests"]
    assert snap.total["all_requests"] == total_all.total["all_requests"]
    assert abs(snap.total["cost"] - total_all.total["cost"]) < 1e-9


def test_fine_collect_model_filter_and_estimate_only_touch_window(tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    entries, start, end, b = _build_window_root(root, anchor)

    def fine(**over):
        ctx = _ctx_of(root, **over)
        return core.collect(core.Context(**{**ctx.__dict__, "hour_start_ms": start,
                                            "hour_end_ms": end, "slot_bucket_ms": b,
                                            "slot_origin_ms": start}))
    glm = fine(model_filter="glm-5.3-flash")
    truth_glm = _truth_entries(tmp_path, entries, start, end, model_filter="glm-5.3-flash")
    assert glm.usage_records == truth_glm.usage_records == 1
    assert glm.total["all_requests"] == 1
    flat = gui_app.window_flat_slots(glm.hourly_total_by_day)
    assert set(flat) == {100}
    # 估算模式只对窗口内未定价记录计价（slot 200 的 a6；窗口外 old1 的未定价记录不参与）
    est = fine(all_models=True)
    truth_est = _truth_entries(tmp_path, entries, start, end, all_models=True)
    assert abs(est.total["cost"] - truth_est.total["cost"]) < 1e-9
    assert est.total["cost"] > 0
    est_flat = gui_app.window_flat_slots(est.hourly_total_by_day)
    assert est_flat[200]["all_requests"] == 1
    # 峰谷固定为高峰：窗口内 DeepSeek 平台价格翻倍
    peak = fine(peak="all")
    truth_peak = _truth_entries(tmp_path, entries, start, end, peak="all")
    assert abs(peak.total["cost"] - truth_peak.total["cost"]) < 1e-9
    assert peak.total["cost"] != fine().total["cost"]


# ---------------------------------------------------------------- 24h 分时子窗口
def test_window24_minute_view_matches_truth_and_freezes_until_closed(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    entries, start, end, b = _build_window_root(root, anchor)
    fixed = _REAL_WINDOW24_BOUNDS(anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms", lambda *a, **k: fixed)
    win = _make_win(qapp, root, "7d")
    try:
        assert [k for k, _ in gui_app.RANGES] == ["today", "7d", "30d", "all"]
        assert "24h" not in [k for k, _ in gui_app.RANGES]
        assert "24 小时" not in [lab for _, lab in gui_app.RANGES]
        w24 = win.open_window24()
        assert w24 is not None and win._window24 is w24
        assert wait_until(qapp, lambda: w24.snap is not None, 12.0), "24 小时窗口未在超时内统计完成"
        assert (w24.start_ms, w24.end_ms, w24.bucket_ms) == (start, end, b)
        assert w24._n == 288
        # 具体分钟区间：轴标签 HH:MM、悬停提示 起–止、区间表时间列
        assert w24._labels[0] == datetime.fromtimestamp(start / 1000, core.CN_TZ).strftime("%H:%M")
        assert "–" in w24._tips[263] and len(w24._tips[263].split("–")[1]) == 5
        assert w24._tips[287] != w24._tips[263]
        assert len(w24.chart._points) == 288
        assert all(set(p) >= {"label", "tip", "value"} for p in w24.chart._points)
        assert w24.chart._points[263]["value"] > 0
        w24._on_metric("requests")
        assert w24.chart._points[263]["value"] == 3  # 同 5 分钟区间 a1 + a2 + 子 agent sub1
        assert w24.chart._points[0]["tip"].startswith(w24._tips[0])

        # KPI / 分时区间表与「窗口内记录真值」一致
        truth = _truth_entries(tmp_path, entries, start, end)
        assert w24._agg()["all_requests"] == truth.total["all_requests"]
        assert abs(w24._agg()["cost"] - truth.total["cost"]) < 1e-9
        assert f"{w24._agg()['cost']:,.2f}" in w24.k_cost.value.text()
        slots_view = w24._slots
        assert len(slots_view) == 288 and slots_view[0][1] == 0 and slots_view[-1][1] == 287
        assert w24.table_mode == "slots"
        # 分时区间表：最新在前，仅含有数据的槽位（0,100,200,263,285,287 中属于本账号集合时）
        labels = [w24.table.item(i, 0).text() for i in range(w24.table.rowCount())]
        assert labels[0].startswith(w24._tips[287].split("–")[0])
        assert all("–" in x for x in labels)
        for i in range(w24.table.rowCount()):
            tag = labels[i]
            idx = w24._tips.index(tag)
            t = _truth_entries(tmp_path, entries, start + idx * b, start + (idx + 1) * b)
            assert w24.table.item(i, 1).text() == f"{t.total['all_requests']:,}"
            if t.total["all_requests"] and t.total["requests"] == 0:
                assert w24.table.item(i, 6).text() == "未定价"
            else:
                assert w24.table.item(i, 6).text() == f"{t.total['cost']:.4f}"

        # 任务明细页签与真值一致
        w24._on_table_mode("tasks")
        assert w24.table_mode == "tasks"
        assert w24.table_title.text() == "任务明细"
        t_all = _truth_entries(tmp_path, entries, start, end)
        assert w24.table.rowCount() == len([r for r in t_all.rows if r["all_requests"]])
        by_title = {w24.table.item(i, 1).text(): i for i in range(w24.table.rowCount())}
        assert "账号A 任务" in by_title
        i_a = by_title["账号A 任务"]
        row_a = next(r for r in t_all.rows if r["sid"] == "sa")
        assert w24.table.item(i_a, 4).text() == f"{row_a['all_requests']:,}"
        assert w24.table.item(i_a, 3).text() == "1"  # 子 agent 1 个
        # 未定价任务在费用列显示「未定价」而不是 0.0000（账号 A 只有一部分未定价，不应标）
        w24._on_table_mode("slots")
        w24._on_metric("cost")

        # —— 冻结验证：主界面继续扫描、新增记录、切账号/口径/区间，窗口内数据均不变 ——
        snap_obj = w24.snap
        kpi_before = _kpi_text(w24.k_cost)
        rows_before = w24.table.rowCount()
        cell_before = w24.table.item(0, 0).text()
        r0 = win._round_no
        full_before = win.full_snap.total["all_requests"]
        _write(root, "sa", [
            {"type": "ai-title", "content": "账号A 任务"},
            *[_usage(e["ts"], e["mid"], e["model"], e["prompt"], e["hit"], e["out"],
                     credit=e["credit"], request_model_id=e["rmid"])
              for e in entries if e["sid"] == "sa"],
            _usage(int((anchor - timedelta(minutes=1)).timestamp() * 1000), "new1",
                   "deepseek-v4.1-flash", 1_000_000, 0, 10_000, credit=7),
        ])
        win.scanner.nudge()
        assert wait_until(qapp, lambda: win._round_no > r0 and win.last_snap is not None, 10.0)
        _settle(qapp)
        assert w24.snap is snap_obj
        assert _kpi_text(w24.k_cost) == kpi_before
        assert w24.table.rowCount() == rows_before and w24.table.item(0, 0).text() == cell_before
        assert w24.table.item(0, 1).text() == "3"  # 仍是 a3 + sub2 + b1，不含 new1
        assert win.full_snap.total["all_requests"] == full_before + 1  # 主界面已刷新（全量快照含窗口外记录）

        # 再点入口：仍返回同一个已冻结窗口，不重算
        assert win.open_window24() is w24 and w24.snap is snap_obj
        # 改变主界面账号 / 口径 不影响已冻结窗口
        win.set_account_filter(ACCT_B)
        qapp.processEvents()
        assert _kpi_text(w24.k_cost) == kpi_before
        win.set_cost_scope("wb")
        qapp.processEvents()
        assert w24.cost_scope == "all" and _kpi_text(w24.k_cost) == kpi_before
        win.set_cost_scope("all")
        win.set_account_filter("")

        # 关闭窗口 → 主界面释放引用 → 重新打开才重新统计（新窗口、新数据、新锚点）
        w24.close()
        _settle(qapp)
        assert win._window24 is None
        anchor2 = anchor + timedelta(minutes=10)
        fixed2 = _REAL_WINDOW24_BOUNDS(anchor2)
        monkeypatch.setattr(gui_app.core, "window24_bounds_ms", lambda *a, **k: fixed2)
        w24b = win.open_window24()
        assert w24b is not None and w24b is not w24
        assert wait_until(qapp, lambda: w24b.snap is not None, 12.0)
        assert w24b.start_ms == fixed2[0] and w24b.end_ms == fixed2[1]
        assert w24b._agg()["all_requests"] == t_all.total["all_requests"] + 1  # 包含 new1
        w24b.close()
        _settle(qapp)
        assert win._window24 is None
    finally:
        win.close()
        qapp.processEvents()


def test_window24_captures_account_model_and_local_scope(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    entries, start, end, b = _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        # 1) 主界面选中账号 A → 窗口只统计 A
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        assert w.job["account"] == ACCT_A
        truth_a = _truth_entries(tmp_path, entries, start, end, account=ACCT_A)
        assert {r["sid"] for r in w.snap.rows} == {"sa"}
        assert w._agg()["all_requests"] == truth_a.total["all_requests"]
        assert f">{truth_a.total['all_requests']:,}<" in w.k_req.value.text()
        # 主界面切到账号 B 不影响窗口
        kpi_before = _kpi_text(w.k_cost)
        win.set_account_filter(ACCT_B)
        qapp.processEvents()
        assert w._agg()["all_requests"] == truth_a.total["all_requests"]
        assert _kpi_text(w.k_cost) == kpi_before
        assert "账号" in w.meta_label.text()
        # 窗口内切金额口径只改本窗口展示，不回写主界面
        main_scope = win.cost_scope
        w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["wb"])
        _settle(qapp)
        assert w.cost_scope == "wb" and win.cost_scope == main_scope
        assert w.meta_label.text().endswith("金额口径 仅平台") or "金额口径 仅平台" in w.meta_label.text()
        truth_a_wb = _truth_entries(tmp_path, entries, start, end, account=ACCT_A)
        assert w._agg()["wb_requests"] == truth_a_wb.total["wb_requests"]
        w.close()
        _settle(qapp)

        # 2) 主界面模型视图 = glm-5.3-flash，账号回到全部 → 窗口只统计该模型
        win.set_account_filter("")
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        w2 = win.open_window24()
        assert wait_until(qapp, lambda: w2.snap is not None, 12.0)
        assert w2.job["model_filter"] == "glm-5.3-flash"
        truth_glm = _truth_entries(tmp_path, entries, start, end, model_filter="glm-5.3-flash")
        assert w2._agg()["all_requests"] == truth_glm.total["all_requests"] == 1
        assert w2.table.rowCount() == 1
        assert "模型 glm-5.3-flash" in w2.meta_label.text()
        w2.close()
        _settle(qapp)

        # 3) 主界面「未定价模型按 Flash 估算」：窗口沿用估算并标注
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        win.scope.setCurrentText("未定价模型按 Flash 估算")
        r0 = win._round_no
        assert wait_until(qapp, lambda: win._round_no > r0 and win.ctx.args.all_models, 10.0)
        w3 = win.open_window24()
        assert wait_until(qapp, lambda: w3.snap is not None, 12.0)
        assert w3.job["estimate"] is True and "估算" in w3.meta_label.text()
        truth_est = _truth_entries(tmp_path, entries, start, end, all_models=True)
        assert abs(w3._agg()["cost"] - truth_est.total["cost"]) < 1e-9
        w3.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_window24_unpriced_cell_and_empty_states(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "u"
    root.mkdir(parents=True)
    (root / "models.json").write_text(json.dumps(MODELS_JSON), encoding="utf-8")
    end = int(anchor.timestamp() * 1000)
    _write(root, "only_unpriced", [
        {"type": "ai-title", "content": "仅未定价"},
        _usage(end - 600_000, "u1", "hy4.1-flash-free", 100_000, 0, 1_000, credit=2),
    ])
    fixed = _REAL_WINDOW24_BOUNDS(anchor)
    # 只有未定价：费用列显示「未定价」、KPI 不误报 0 元、每百积分无值
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms", lambda *a, **k: fixed)
    win = _make_win(qapp, root, "7d")
    try:
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 6).text() == "未定价"
        assert w.table.item(0, 1).text() == "1"
        assert "含未定价调用" in w.k_cost.sub.text()
        w._on_table_mode("tasks")
        assert w.table.rowCount() == 1 and w.table.item(0, 10).text() == "未定价"
        w._on_metric("requests")
        assert w.chart_total.text() == "1"
        w.close()
        _settle(qapp)

        # 窗口内没有任何记录：空态不崩、表格为空、费用 ¥0
        far_anchor = anchor + timedelta(days=2)
        monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                            lambda *a, **k: _REAL_WINDOW24_BOUNDS(far_anchor))
        w2 = win.open_window24()
        assert wait_until(qapp, lambda: w2.snap is not None, 12.0)
        assert w2._agg()["all_requests"] == 0
        assert w2.table.rowCount() == 0
        assert "¥0.00" in w2.k_cost.value.text()
        w2.close()
        _settle(qapp)

        # R3 低-2：加载先绘出「正在统计…」，随后 collect 失败 → 表格空态必须重绘为「统计失败」
        gate = threading.Event()

        def gated_fail(_ctx):
            gate.wait(5.0)
            raise RuntimeError("boom")

        seen = {"paints": 0, "text": None}
        monkeypatch.setattr(core, "collect", gated_fail)
        w3 = win.open_window24()

        class _PaintSpy(QObject):
            def eventFilter(self, obj, ev):
                if ev.type() == QEvent.Paint:
                    seen["paints"] += 1
                    seen["text"] = w3.table.empty_text
                return False

        spy = _PaintSpy()
        w3.table.viewport().installEventFilter(spy)
        assert wait_until(qapp, lambda: seen["paints"] >= 1, 8.0)
        assert seen["text"] == "正在统计近 24 小时…"
        gate.set()
        assert wait_until(qapp, lambda: w3.status.text().startswith("统计失败"), 10.0)
        _settle(qapp)
        assert w3.table.empty_text == "统计失败"
        assert seen["text"] == "统计失败"
        w3.table.viewport().removeEventFilter(spy)
        w3.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_window24_does_not_touch_main_price_or_detail_windows(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        detail = next(r for r in win.full_snap.rows if r["sid"] == "sa")
        win.open_detail(detail)
        dlg = win.details["sa"]
        assert dlg.range_seg._keys == [k for k, _ in gui_app.RANGES]
        assert "24h" not in dlg.range_seg._keys
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        # 价格变化窗口仍使用实时快照（自然日口径），不是 24 小时窗口快照
        win.open_price_window()
        pw = win._price_window
        assert pw is not None and pw.snap is win.last_snap
        assert pw.range_seg._keys == [k for k, _ in gui_app.DAY_RANGES]
        # 主界面切区间 / 模型 / 详情窗口刷新照常工作，不被 24h 窗口干扰
        win.range_seg._buttons[win.range_seg._keys.index("all")].click()
        qapp.processEvents()
        assert win.range_key == "all" and win.last_snap is not None
        assert len(win.rows) >= 1
        dlg.set_snapshot(win.last_snap)
        assert dlg.snap is win.last_snap
        assert pw.snap is win.last_snap
        # 24 小时窗口自身仍保持原冻结快照（未随主界面切 to all 重算）
        assert w.snap is not win.last_snap and w.snap.window_end_ms > 0
        # 主窗口导出仍是自然日口径（不含 hour_window 字段）
        out = tmp_path / "exp.json"
        win.export_to("json", str(out))
        data = json.loads(out.read_text(encoding="utf-8"))
        assert data.get("hour_window") is None
        w.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()



def test_midnight_crossing_slot_merges_both_days_and_subagents(tmp_path):
    """窗口起点落在 23:57 时，槽位 0 跨午夜（23:57–00:02）：两天的桶必须合并，子 agent 两天都要计入。"""
    start_dt = datetime(2026, 12, 25, 23, 57, 0, tzinfo=core.CN_TZ)
    start = int(start_dt.timestamp() * 1000)
    end = start + core.WINDOW24_SPAN_MS
    b = core.WINDOW24_BUCKET_MS
    root = tmp_path / "mid"
    root.mkdir(parents=True)
    (root / "models.json").write_text(json.dumps(MODELS_JSON), encoding="utf-8")
    t_d1 = int(datetime(2026, 12, 25, 23, 58, 30, tzinfo=core.CN_TZ).timestamp() * 1000)
    t_d2 = int(datetime(2026, 12, 26, 0, 1, 30, tzinfo=core.CN_TZ).timestamp() * 1000)
    rows = [_usage(t_d1, "m1", "deepseek-v4.1-flash", 100_000, 0, 1_000, credit=1),
            _usage(t_d2, "m2", "deepseek-v4.1-flash", 200_000, 0, 2_000, credit=2)]
    _write(root, "sa", rows)
    sub_dir = root / "projects" / "p" / "sa" / "subagents"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub_rows = [
        {"role": "user", "content": [{"text": '<team summary="Grid for demo">'}], "timestamp": t_d1},
        _usage(t_d1, "s1", "deepseek-v4.1-flash", 50_000, 0, 500, credit=1),
        _usage(t_d2, "s2", "deepseek-v4.1-flash", 60_000, 0, 600, credit=1),
    ]
    (sub_dir / "agent-grid.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in sub_rows) + "\n", encoding="utf-8")
    ctx = _ctx_of(root)
    ctx = core.Context(**{**ctx.__dict__, "hour_start_ms": start, "hour_end_ms": end,
                          "slot_bucket_ms": b, "slot_origin_ms": start})
    snap = core.collect(ctx)
    assert snap.usage_records == 4
    flat = gui_app.window_flat_slots(snap.hourly_total_by_day)
    assert set(flat) == {0}
    assert flat[0]["all_requests"] == 4  # 2 主记录（分属两天）+ 2 子 agent 记录
    assert snap.rows[0]["all_requests"] == 4
    # 槽位说明跨午夜展示两端时间；槽位展开同时覆盖前后两个自然日
    s0, e0 = gui_app.window24_slot_bounds(snap, 0)
    assert (s0.hour, s0.minute, e0.hour, e0.minute) == (23, 57, 0, 2)
    assert gui_app.window_slot_days(snap, 0) == ["2026-12-25", "2026-12-26"]
    pairs = gui_app.window_slot_pairs(snap)
    assert len(pairs) == 289 and ("2026-12-25", 0) in pairs and ("2026-12-26", 0) in pairs
    assert len(pairs) == len(set(pairs))
    # 子 agent 在跨午夜槽位两天各一笔都要计入（只读单一自然日会漏掉另一天）
    subs = gui_app.sub_stats_in_slots(snap, "sa", pairs)
    assert len(subs) == 1 and subs[0]["all_requests"] == 2 and subs[0]["requests"] == 2


# ---------------------------------------------------------------- R1 复审修复回归
def test_window24_reject_esc_while_loading_stops_loader_without_crash(qapp, tmp_path, monkeypatch):
    """高-1：加载中按 Esc（QDialog.reject）必须先断开并等待后台线程，再销毁窗口。"""
    import time as _time
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        real_collect = core.collect

        def slow_collect(ctx):
            _time.sleep(0.8)
            return real_collect(ctx)

        monkeypatch.setattr(gui_app.core, "collect", slow_collect)
        w = win.open_window24()
        loader = w._loader
        assert loader is not None and loader.isRunning()
        assert w.snap is None
        w.reject()  # 与 Esc 相同的 QDialog.reject 路径
        assert w._closing is True
        assert w._loader is None
        assert not loader.isRunning(), "reject 返回前必须等后台统计线程结束"
        assert win._window24 is None  # closed 信号已发出，主窗口释放引用
        _settle(qapp)
        assert w.snap is None, "已关闭的窗口不得再被迟到结果渲染"
    finally:
        monkeypatch.setattr(gui_app.core, "collect", real_collect)
        win.close()
        qapp.processEvents()
    # 修复后重新打开应正常完成
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win2 = _make_win(qapp, root, "7d")
    try:
        w2 = win2.open_window24()
        assert wait_until(qapp, lambda: w2.snap is not None, 12.0)
        w2.close()
        _settle(qapp)
    finally:
        win2.close()
        qapp.processEvents()


def _unpriced_root(root, anchor: datetime):
    """平台未定价(hy4.1-flash-free) + 自定义端点未定价自付(custom-local:my-api-model) + 一笔已计价 GLM。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "my-api-model", "name": "MyAPI", "vendor": "Custom",
         "url": "https://api.example.com"},
    ]), encoding="utf-8")
    end = int(anchor.timestamp() * 1000)
    rows = [
        {"type": "ai-title", "content": "未定价混合任务"},
        _usage(end - 5 * 60_000, "p1", "hy4.1-flash-free", 100_000, 0, 1_000, credit=2),
        _usage(end - 15 * 60_000, "p2", "hy4.1-flash-free", 200_000, 0, 2_000, credit=3),
        _usage(end - 25 * 60_000, "a1", "qwen4-35b-a3b-custom", 300_000, 0, 3_000,
               credit=None, request_model_id="custom-local:my-api-model"),
        _usage(end - 35 * 60_000, "g1", "glm-5.3-flash", 400_000, 0, 4_000, credit=5),
    ]
    _write(root, "s1", rows)
    return end


def test_window24_single_model_unpriced_and_custom_endpoint_labels(qapp, tmp_path, monkeypatch):
    """中-1 / 低-1：单模型未定价与 custom-local 未定价在任务表、分时表都标「未定价」。"""
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "unp"
    _unpriced_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        # 采集结果里同时留档原始名与规范名未定价计数
        base = win.full_snap.rows[0]
        assert base["unpriced_canon"]["hy4.1-flash"] == 2
        assert base["unpriced_canon"]["my-api-model"] == 1
        assert base["unpriced"]["hy4.1-flash-free"] == 2

        # 1) 单模型视图 = 平台未定价模型 hy4.1-flash
        win.model_box.setCurrentText("hy4.1-flash")
        _settle(qapp)
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        assert w.job["model_filter"] == "hy4.1-flash"
        assert "含未定价调用" in w.k_cost.sub.text()
        # 分时区间表：未定价段的费用列是「未定价」
        w._on_table_mode("slots")
        _settle(qapp)
        assert w.table.rowCount() == 2
        assert {w.table.item(i, 6).text() for i in range(2)} == {"未定价"}
        # 任务明细表：单模型未定价也必须标「未定价」（修复前误显示 0.0000）
        for scope in ("all", "wb"):
            w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS[scope])
            _settle(qapp)
            w._on_table_mode("tasks")
            _settle(qapp)
            assert w.table.rowCount() == 1, scope
            assert w.table.item(0, 10).text() == "未定价", (scope, w.table.item(0, 10).text())
        w.close()
        _settle(qapp)

        # 2) 单模型视图 = 自定义端点未定价自付模型 my-api-model
        win.model_box.setCurrentText("my-api-model")
        _settle(qapp)
        w2 = win.open_window24()
        assert wait_until(qapp, lambda: w2.snap is not None, 12.0)
        assert w2.job["model_filter"] == "my-api-model"
        for scope in ("all", "api"):
            w2.scope_btn.setCurrentText(gui_app.SCOPE_LABELS[scope])
            _settle(qapp)
            w2._on_table_mode("slots")
            _settle(qapp)
            assert w2.table.rowCount() == 1, scope
            assert w2.table.item(0, 6).text() == "未定价", (scope, w2.table.item(0, 6).text())
            w2._on_table_mode("tasks")
            _settle(qapp)
            assert w2.table.rowCount() == 1, scope
            assert w2.table.item(0, 10).text() == "未定价", (scope, w2.table.item(0, 10).text())
        w2.close()
        _settle(qapp)

        # 3) 全部模型视图：自定义端点未定价的槽位在分时表也必须是「未定价」（低-1）
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        _settle(qapp)
        w3 = win.open_window24()
        assert wait_until(qapp, lambda: w3.snap is not None, 12.0)
        for scope in ("all", "api"):
            w3.scope_btn.setCurrentText(gui_app.SCOPE_LABELS[scope])
            _settle(qapp)
            w3._on_table_mode("slots")
            _settle(qapp)
            costs = [w3.table.item(i, 6).text() for i in range(w3.table.rowCount())]
            assert "0.0000" not in costs, (scope, costs)
        # glm 已计价记录仍在全部/平台口径下正常计费
        w3.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["wb"])
        w3._on_table_mode("slots")
        _settle(qapp)
        costs = [w3.table.item(i, 6).text() for i in range(w3.table.rowCount())]
        assert any(c not in ("未定价", "0.0000") for c in costs)
        w3.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_window24_table_mode_switch_resets_tooltips_and_alignment(qapp, tmp_path, monkeypatch):
    """低-2：任务明细 ↔ 分时区间互切后不能残留对方列的 tooltip / 对齐。"""
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.item(0, 1).toolTip() != ""
        assert w.table.item(0, 3).toolTip() != ""
        # 切回分时区间：之前任务列写进去的 tooltip 必须清掉；第 0 列左对齐、数值列右对齐
        w._on_table_mode("slots")
        _settle(qapp)
        for i in range(w.table.rowCount()):
            for j in range(len(w.SLOT_HEADS)):
                assert w.table.item(i, j).toolTip() == "", (i, j, w.table.item(i, j).toolTip())
        assert int(w.table.item(0, 0).textAlignment()) == int(Qt.AlignLeft | Qt.AlignVCenter)
        assert int(w.table.item(0, 1).textAlignment()) == int(Qt.AlignRight | Qt.AlignVCenter)
        # 再切到任务明细：任务列/序号列必须回到左对齐，且不残留分时表的空 tooltip 干扰
        w._on_table_mode("tasks")
        _settle(qapp)
        assert int(w.table.item(0, 0).textAlignment()) == int(Qt.AlignLeft | Qt.AlignVCenter)
        assert int(w.table.item(0, 1).textAlignment()) == int(Qt.AlignLeft | Qt.AlignVCenter)
        assert int(w.table.item(0, 4).textAlignment()) == int(Qt.AlignRight | Qt.AlignVCenter)
        assert w.table.item(0, 1).toolTip() != ""
        assert all(w.table.item(0, j).toolTip() == "" for j in (0, 4, 5, 6, 7, 8, 9, 10))
        w.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_shot_grab_flushes_pending_layout_before_capture(qapp):
    """截图冒烟补充：--shot 抓图前必须先落地排队的 LayoutRequest，否则抓到数值被裁切的中间态。"""
    w = QWidget()
    lay = QVBoxLayout(w)
    lab = QLabel("--")
    lab.setWordWrap(True)
    lab.setFixedWidth(120)
    lay.addWidget(lab)
    lay.addStretch(1)
    w.resize(200, 300)
    w.show()
    _settle(qapp)
    assert lab.height() < 20
    lab.setText("很长的文本" * 8)
    assert lab.height() < 20, "前提：布局请求尚未处理时仍是旧高度"
    pix = gui_app._shot_grab(w)
    assert lab.height() == lab.heightForWidth(lab.width()) and lab.height() > 20
    assert not pix.isNull() and (pix.width(), pix.height()) == (200, 300)
    w.close()
    _settle(qapp)


def test_settings_hint_not_clipped_and_alias_draft_survives_refresh(qapp, tmp_path, monkeypatch):
    """低-3：设置面板提示不硬裁；低-5：未保存备注名失焦后自动刷新也不能被清空。"""
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    win = _make_win(qapp, root, "7d")
    win.show()
    try:
        win.toggle_settings()
        _settle(qapp)
        panel = win.settings
        # 导出提示改为自绘省略号标签且带完整悬停文本，不再是无省略号的硬裁 QLabel
        labels = [w for w in panel.findChildren(gui_app.ElidedLabel)
                  if "CSV" in w.text()]
        assert labels and labels[0].toolTip() == labels[0].text()
        assert "每日与分时" in labels[0].toolTip()
        # 切到 B，写入草稿（仅程序式 setText，不发射 textEdited——模拟自动化/系统填充），
        # 失去焦点后真实扫描一轮，草稿必须保留
        items = [win.account_box.itemData(i) for i in range(win.account_box.count())]
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        panel.alias_edit.setText("未保存草稿")
        panel.setFocus()
        _settle(qapp)
        assert not panel.alias_edit.hasFocus()
        r0 = win._round_no
        win.scanner.nudge()
        assert wait_until(qapp, lambda: win._round_no > r0, 10.0)
        _settle(qapp)
        assert panel.alias_edit.text() == "未保存草稿"
        win._sync_settings_panel()
        assert panel.alias_edit.text() == "未保存草稿"
        win._sync_account_options(win.full_snap)
        assert panel.alias_edit.text() == "未保存草稿"
        # 保存后按清洗值回填、草稿基线重置；再次同步仍为已保存值
        panel.alias_save.click()
        _settle(qapp)
        assert win._account_aliases[ACCT_B] == "未保存草稿"
        assert panel.alias_edit.text() == "未保存草稿"
        win._sync_settings_panel()
        assert panel.alias_edit.text() == "未保存草稿"
        # R3 低-1：无草稿且聚焦时自动刷新不得 setText（会清空选区/撤销栈并把光标移到末尾）
        panel.alias_edit.setFocus()
        panel.alias_edit.setSelection(0, 2)
        _settle(qapp)
        assert panel.alias_edit.selectedText() == "未保"
        r1 = win._round_no
        win.scanner.nudge()
        assert wait_until(qapp, lambda: win._round_no > r1, 10.0)
        _settle(qapp)
        assert panel.alias_edit.selectedText() == "未保"
        assert panel.alias_edit.cursorPosition() == 2
        panel.alias_edit.setCursorPosition(0)
        win._sync_settings_panel()
        assert panel.alias_edit.cursorPosition() == 0
        # 草稿切账号即丢弃、不串号；改回与已保存一致则视为干净
        win.account_box.setCurrentIndex(items.index(ACCT_A))
        _settle(qapp)
        assert win.account_filter == ACCT_A and panel.alias_edit.text() == ""
        panel.alias_edit.setText("A 的草稿")
        panel.alias_edit.setText("")
        win._sync_settings_panel()
        assert panel.alias_edit.text() == ""
        panel.alias_edit.setText("A 的草稿")
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        assert win.account_filter == ACCT_B and panel.alias_edit.text() == "未保存草稿"
        win.account_box.setCurrentIndex(items.index(ACCT_A))
        _settle(qapp)
        assert panel.alias_edit.text() == ""
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        assert panel.alias_edit.text() == "未保存草稿"
        # 关闭再打开面板：未保存输入被丢弃，回填已保存值
        win.toggle_settings()
        _settle(qapp)
        panel.alias_edit.setText("临时输入")
        panel.close()
        _settle(qapp)
        win.toggle_settings()
        _settle(qapp)
        assert panel.alias_edit.text() == "未保存草稿"
        panel.close()
    finally:
        win.close()
        qapp.processEvents()


def test_prefs_rejects_cross_drive_and_non_whitelisted_avatar_names(tmp_path, monkeypatch):
    """低-6：头像文件名白名单（16 位 hex.png），跨盘符名与路径分隔符一律丢弃；非字符串别名丢弃。"""
    cfg = tmp_path / "cfg"
    av = cfg / "avatars"
    av.mkdir(parents=True)
    tiny = QImage(4, 4, QImage.Format_ARGB32)
    tiny.fill(QColor("#112233"))
    assert tiny.save(str(av / "evil.png"), "PNG")
    evil = QImage(8, 8, QImage.Format_ARGB32)
    evil.fill(QColor("#FF0000"))
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    assert evil.save(str(cwd_dir / "evil.png"), "PNG")
    monkeypatch.chdir(cwd_dir)
    monkeypatch.setenv("WORKBUDDY_TOKEN_COST_CONFIG_DIR", str(cfg))
    (cfg / "settings.json").write_text(json.dumps({
        "avatars": {"u_drive": "D:evil.png", "u_rel": "../evil.png", "u_abs": str(av / "evil.png"),
                    "u_ok": "0123456789abcdef.png", "u_bad": "evil.png"},
        "aliases": {"u1": 123, "u2": ["a"], "u3": {"x": 1}, "u4": "  <b>主号</b>  "},
    }, ensure_ascii=False), encoding="utf-8")
    prefs = gui_app.load_prefs()
    assert prefs["avatars"] == {"u_ok": "0123456789abcdef.png"}
    assert prefs["aliases"] == {"u4": "主号"}
    for key in ("u_drive", "u_rel", "u_abs", "u_bad"):
        assert gui_app.avatar_image_for(key) is None
    # 直接手改已加载的 avatars 映射也不能越出 avatars/ 目录
    p2 = gui_app.load_prefs()
    p2["avatars"]["u_drive"] = "D:evil.png"
    (cfg / "settings.json").write_text(json.dumps(p2), encoding="utf-8")
    assert gui_app.avatar_image_for("u_drive") is None
    # 正常 16 位 hex 文件名可读取
    ok_name = hashlib_sha("u_ok")
    ok_img = QImage(6, 6, QImage.Format_ARGB32)
    ok_img.fill(QColor("#00FF00"))
    assert ok_img.save(str(av / ok_name), "PNG")
    (cfg / "settings.json").write_text(json.dumps({"avatars": {"u_ok": ok_name}}), encoding="utf-8")
    got = gui_app.avatar_image_for("u_ok")
    assert got is not None and got.width() == 6


def hashlib_sha(uid: str) -> str:
    import hashlib as _h
    return _h.sha1((uid or "__all__").encode("utf-8")).hexdigest()[:16] + ".png"


def test_cli_shot_24h_combined_with_shot_settings(tmp_path):
    """低-4：--shot-24h 与 --shot-settings 组合调用不再因 Popup 被激活关闭而超时。"""
    import subprocess
    import sys
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    p24 = tmp_path / "w24.png"
    pset = tmp_path / "settings.png"
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["WORKBUDDY_TOKEN_COST_CONFIG_DIR"] = str(tmp_path / "cfg")
    repo = str(Path(__file__).resolve().parent.parent)
    r = subprocess.run(
        [sys.executable, "gui_app.py", "--root", str(root), "--offline", "--range", "7d",
         "--shot-24h", str(p24), "--shot-settings", str(pset)],
        cwd=repo, env=env, capture_output=True, text=True, timeout=70)
    assert r.returncode == 0, (r.returncode, r.stderr[-500:])
    assert p24.is_file() and p24.stat().st_size > 2000
    assert pset.is_file() and pset.stat().st_size > 2000

# ---------------------------------------------------------------- 工具栏 / 窄屏 / 下拉弹层
def _center_in(win, widget, card):
    p = widget.mapTo(card, widget.rect().center())
    return p.x(), p.y()


def _no_overlap(win, widgets, card):
    spans = []
    for w in widgets:
        tl = w.mapTo(card, w.rect().topLeft())
        assert tl.x() >= 0 and tl.y() >= 0, (w, tl.x(), tl.y())
        assert tl.x() + w.width() <= card.width() + 1, (w, tl.x() + w.width(), card.width())
        spans.append((tl.x(), tl.x() + w.width(), w))
    spans.sort(key=lambda t: t[0])
    for (_, right, wa), (left, _r, wb) in zip(spans, spans[1:]):
        assert right <= left + 1, (wa, wb, right, left)


def test_toolbar_two_rows_and_low_frequency_controls_in_settings(qapp, tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    win = _make_win(qapp, root, "7d")
    win.resize(1280, 900)
    win.show()
    _settle(qapp)
    try:
        card = win.toolbar_card
        assert card.height() == 88
        rows = [
            [win.range_seg, win.range_btn, win.window24_btn, win.report_btn, win.range_note],
            [*win._filter_labels, win.model_box, win.search, win.exclude,
             win.trend_btn, win.price_btn, win.refresh_btn],
        ]
        assert [lab.text() for lab in win._filter_labels] == ["模型视图"]
        assert win.window24_btn.text() == "24 小时分时"
        assert "冻结" in win.window24_btn.toolTip() or "不刷新" in win.window24_btn.toolTip()
        assert win.report_btn.text() == "生成使用报告"
        assert win.toolbar_card.isAncestorOf(win.report_btn)
        centers = []
        for row in rows:
            ys = []
            for w in row:
                assert w.isVisible() and w.width() > 0 and w.height() > 0
                x, y = _center_in(win, w, card)
                assert 0 <= x <= card.width() and 0 <= y <= card.height(), (w, x, y)
                ys.append(y)
            assert max(ys) - min(ys) <= 4, (row, ys)
            _no_overlap(win, row, card)
            centers.append(ys)
        assert max(centers[0]) < min(centers[1])

        # 低频控件已全部收进设置面板，不在工具栏卡片里
        for w in (win.account_box, win.scope, win.peak, win.interval_box,
                  win.pause_btn, win.export_btn):
            assert not card.isAncestorOf(w), w
            assert win.settings.isAncestorOf(w), w
        assert win.settings.isAncestorOf(win.settings.avatar)
        assert win.settings.isAncestorOf(win.settings.alias_edit)
        assert win.settings.isAncestorOf(win.settings.change_avatar_btn)
        assert isinstance(win.avatar_btn, gui_app.AvatarWidget)
        assert win.avatar_btn.width() == win.avatar_btn.height() == 36
        # 头像在右上角：位于标题栏、在置顶/关闭左侧
        assert win.avatar_btn.parent() is win.titlebar
        assert win.avatar_btn.mapTo(win.titlebar, QPoint(0, 0)).x() > win.width() * 0.6

        # 1120：标签仍在、不溢出、不重叠
        win.resize(1120, 800)
        _settle(qapp)
        assert all(not lab.isHidden() for lab in win._filter_labels)
        assert card.minimumSizeHint().width() <= card.width()
        for row in rows:
            _no_overlap(win, row, card)
    finally:
        win.close()
        qapp.processEvents()


def test_toolbar_narrow_first_show_and_hidden_resize_reappear(qapp, tmp_path):
    """R2 遗留缺陷：窄屏首启 / 隐藏期间改尺寸后再显示，标签显隐必须跟随卡片实际宽度。"""
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    win = gui_app.MainWindow(_opts60(root, "7d"))
    try:
        # 首启前直接缩到 760（模拟小屏 main() 先 resize 再 show）
        win.resize(760, 800)
        assert win.width() <= 800
        win.show()
        assert wait_until(qapp, lambda: win.last_snap is not None, 8.0)
        _settle(qapp)
        card = win.toolbar_card
        assert win.width() <= 800
        assert all(lab.isHidden() for lab in win._filter_labels), "首启窄屏标签应已收起"
        rows = [
            [win.range_seg, win.range_btn, win.window24_btn, win.report_btn, win.range_note],
            [w for w in (win._filter_labels[0], win.model_box, win.search, win.exclude,
                         win.trend_btn, win.price_btn, win.refresh_btn) if not w.isHidden()],
        ]
        for row in rows:
            _no_overlap(win, row, card)

        # 隐藏期间拉宽到 1280 再显示：标签应恢复
        win.hide()
        win.resize(1280, 900)
        win.show()
        _settle(qapp)
        assert all(not lab.isHidden() for lab in win._filter_labels), "隐藏期间拉宽后标签应恢复"
        assert all(w.isVisible() for w in (win.model_box, win.search, win.refresh_btn))

        # 隐藏期间再缩窄到 760 后显示：标签再次收起且不重叠
        win.hide()
        win.resize(760, 800)
        win.show()
        _settle(qapp)
        assert all(lab.isHidden() for lab in win._filter_labels)
        _no_overlap(win, [w for w in (win.model_box, win.search, win.exclude, win.trend_btn,
                                      win.price_btn, win.refresh_btn) if not w.isHidden()], card)
    finally:
        win.close()
        qapp.processEvents()


def test_combo_popup_expands_fully_without_clipping(qapp):
    # 1) 每 100 积分模型下拉（原问题：只露出 1 行半 + 滚动箭头）
    c = gui_app.ModelCombo()
    c.set_options(["deepseek-flash", "deepseek-v4-pro", "kimi-k3.2-flash", "glm-5.3-flash"],
                  "deepseek-flash", True)
    c.resize(140, 22)
    c.show()
    _settle(qapp)
    c.showPopup()
    _settle(qapp)
    v = c.view()
    popup = v.window()
    row_h = gui_app.ComboItemDelegate.ROW_H
    assert popup.height() >= 4 * row_h
    assert v.viewport().height() >= 4 * row_h
    for i in range(4):
        r = v.visualRect(v.model().index(i, 0))
        assert r.top() >= 0 and r.top() + r.height() <= v.viewport().height(), (i, r)
        assert r.height() == row_h
    c.hidePopup()
    c.close()

    # 2) 普通下拉（账号/计价范围同款 ChevronCombo）：全部条目一次展开
    combo = gui_app.ChevronCombo([f"账号 {i}" for i in range(8)])
    combo.resize(180, 30)
    combo.show()
    _settle(qapp)
    combo.showPopup()
    _settle(qapp)
    v2 = combo.view()
    assert v2.viewport().height() >= 8 * row_h
    for i in range(8):
        r = v2.visualRect(v2.model().index(i, 0))
        assert r.top() + r.height() <= v2.viewport().height()
    combo.hidePopup()
    combo.close()

    # 3) 超过 maxVisibleItems 时才滚动，且滚动范围可达最后一项
    big = gui_app.ChevronCombo([f"项 {i}" for i in range(24)])
    big.resize(180, 30)
    big.show()
    _settle(qapp)
    big.showPopup()
    _settle(qapp)
    v3 = big.view()
    visible = min(24, big.maxVisibleItems())
    assert visible >= 12
    assert v3.viewport().height() >= visible * row_h
    assert v3.verticalScrollBar().maximum() > 0
    big.hidePopup()
    big.close()


def test_wide_window_model_combo_popup_is_full(qapp, tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    win = _make_win(qapp, root, "7d")
    win.show()
    _settle(qapp)
    try:
        combo = win.model_box
        combo.showPopup()
        _settle(qapp)
        v = combo.view()
        n = combo.count()
        assert n >= 3
        row_h = gui_app.ComboItemDelegate.ROW_H
        assert v.viewport().height() >= min(n, combo.maxVisibleItems()) * row_h
        last = v.visualRect(v.model().index(min(n, combo.maxVisibleItems()) - 1, 0))
        assert last.top() + last.height() <= v.viewport().height()
        combo.hidePopup()
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- 头像设置面板 / 账号命名 / 头像裁剪
def test_settings_toggle_controls_and_close(qapp, tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    win = _make_win(qapp, root, "7d")
    win.resize(1280, 900)
    win.show()
    _settle(qapp)
    try:
        assert not win.settings.isVisible()
        win.avatar_btn.click()
        _settle(qapp)
        panel = win.settings
        assert panel.isVisible()
        assert panel.width() == 376
        scr = QApplication.screenAt(win.frameGeometry().center()) or QApplication.primaryScreen()
        avail = scr.availableGeometry()
        g = panel.frameGeometry()
        assert avail.left() - 1 <= g.left() and g.right() <= avail.right() + 1
        assert avail.top() - 1 <= g.top() and g.bottom() <= avail.bottom() + 1
        # 再次点击头像关闭
        win.avatar_btn.click()
        _settle(qapp)
        assert not panel.isVisible()
        win.toggle_settings()
        _settle(qapp)
        assert panel.isVisible()

        # 更新间隔 / 暂停 / 导出 / 计价范围 / 峰谷计价 都在面板里且真实生效
        assert win.interval_box.currentText() == "3s"
        win.interval_box.setCurrentText("10s")
        _settle(qapp)
        assert win.scanner.interval == 10.0
        assert "10s" in win.live_text.text()
        win.pause_btn.click()
        _settle(qapp)
        assert win.scanner.paused is True and win.pause_btn.text() == "继续"
        assert win.live_text.text() == "已暂停"
        win.pause_btn.click()
        _settle(qapp)
        assert win.scanner.paused is False and win.pause_btn.text() == "暂停"
        assert "10s" in win.live_text.text()

        menu = win.export_btn.menu()
        assert menu is not None and len(menu.actions()) == 2
        assert win.export_btn.text() == "导出"
        assert any("CSV" in a.text() for a in menu.actions())
        assert any("JSON" in a.text() for a in menu.actions())

        r0 = win._round_no
        win.peak.setCurrentText("全部按高峰")
        assert win.ctx.args.peak == "all"
        assert wait_until(qapp, lambda: win._round_no > r0, 10.0)
        r1 = win._round_no
        win.scope.setCurrentText("未定价模型按 Flash 估算")
        assert win.ctx.args.all_models is True
        assert wait_until(qapp, lambda: win._round_no > r1, 10.0)
        assert win.ctx.args.include_pro is False
        panel.close()
        _settle(qapp)
        assert not panel.isVisible()
    finally:
        win.close()
        qapp.processEvents()


def test_account_alias_persist_display_and_readonly_root(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    before = sorted((str(p.relative_to(root)), p.stat().st_size) for p in root.rglob("*") if p.is_file())
    win = _make_win(qapp, root, "7d")
    try:
        # 全部账号：命名与换头像禁用
        win.toggle_settings()
        _settle(qapp)
        assert not win.settings.alias_edit.isEnabled()
        assert not win.settings.change_avatar_btn.isEnabled()
        assert not win.settings.alias_save.isEnabled()
        # 切到历史账号 B：可命名
        items = [win.account_box.itemData(i) for i in range(win.account_box.count())]
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        assert win.account_filter == ACCT_B
        assert win.settings.alias_edit.isEnabled() and win.settings.change_avatar_btn.isEnabled()
        raw = "<b>小号</b> 备用 账号名字特别长超过十六个字符的部分"
        win.settings.alias_edit.setText(raw)
        win.settings.alias_save.click()
        _settle(qapp)
        expect_alias = gui_app.clean_alias(raw)
        assert expect_alias == "小号 备用 账号名字特别长超过十"  # 25 字截到 16
        assert len(expect_alias) <= gui_app.ALIAS_MAX_LEN
        assert "<" not in expect_alias and ">" not in expect_alias
        label_b = gui_app.account_label(ACCT_B, win._account_labels, win._account_aliases)
        assert label_b == f"{expect_alias} · {ACCT_B[:8]}"
        assert win.account_box.currentText() == label_b
        tip = win.account_box.itemData(items.index(ACCT_B), Qt.ToolTipRole)
        assert "备注名" in tip and expect_alias in tip
        assert win.settings.acct_title.text() == label_b
        assert win.settings.alias_edit.text() == expect_alias
        # 保存到本机配置目录，不在只读数据源 root 内
        cfg = gui_app._config_dir()
        saved = json.loads((cfg / "settings.json").read_text(encoding="utf-8"))
        assert saved["aliases"][ACCT_B] == expect_alias
        after = sorted((str(p.relative_to(root)), p.stat().st_size) for p in root.rglob("*") if p.is_file())
        assert after == before, "命名不得写入 ~/.workbuddy 数据源"
        # 标题栏 / 提示 / 任务表 hint 同步显示别名
        assert expect_alias in win.avatar_btn.toolTip()
        assert expect_alias in win.table_hint.text()
        # 重新打开窗口仍能读到别名
        win2 = _make_win(qapp, root, "7d", ACCT_B)
        try:
            assert expect_alias in win2.account_box.currentText()
            assert expect_alias in win2.settings.acct_title.text()
        finally:
            win2.close()
            qapp.processEvents()
        # 其他账号不受影响
        label_a = gui_app.account_label(ACCT_A, win._account_labels, win._account_aliases)
        assert label_a == f"{NICK_A} · {ACCT_A[:8]}"
        # 留空保存：恢复默认显示并移除备注
        win.settings.alias_edit.setText("   ")
        win.settings.alias_save.click()
        _settle(qapp)
        assert win.account_box.currentText() == f"账号 {ACCT_B[:8]}"
        assert win.settings.alias_edit.text() == ""
        saved = json.loads((cfg / "settings.json").read_text(encoding="utf-8"))
        assert ACCT_B not in saved.get("aliases", {})
        # 损坏的配置文件不影响启动
        (cfg / "settings.json").write_text("{bad json", encoding="utf-8")
        assert gui_app.load_prefs() == {"aliases": {}, "avatars": {}}
        # 全部账号选择下调用保存/换头像给出提示而不是崩溃
        win.set_account_filter("")
        qapp.processEvents()
        assert win.save_alias() is False
        assert win.apply_avatar_image(QImage(10, 10, QImage.Format_ARGB32)) is False
        win.settings.close()
    finally:
        win.close()
        qapp.processEvents()


def _quadrant_image() -> QImage:
    img = QImage(400, 200, QImage.Format_ARGB32)
    img.fill(QColor("#1B2A44"))
    for y in range(100, 200):
        for x in range(200, 400):
            img.setPixelColor(x, y, QColor("#E0A000"))
    return img


def test_avatar_crop_zoom_pan_render_and_persist(qapp, tmp_path):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    _build_window_root(root, anchor)
    img = _quadrant_image()
    stage = gui_app.AvatarCropStage(img, 280)
    out = stage.render_image(gui_app.AVATAR_OUTPUT_PX)
    assert out.width() == out.height() == gui_app.AVATAR_OUTPUT_PX
    # 圆形蒙版：四角透明、中心不透明
    for pt in ((0, 0), (255, 0), (0, 255), (255, 255)):
        assert out.pixelColor(*pt).alpha() == 0
    assert out.pixelColor(128, 128).alpha() == 255
    opaque = sum(1 for y in range(0, 256, 4) for x in range(0, 256, 4)
                 if out.pixelColor(x, y).alpha() > 0)
    sampled = len(range(0, 256, 4)) ** 2
    assert 0.72 < opaque / sampled < 0.84  # ≈ π/4
    # 放大后向右下平移：输出中心应落在右下象限的橙色块
    stage.set_zoom(2.0)
    stage.cx, stage.cy = 300.0, 150.0
    stage._clamp()
    out2 = stage.render_image(256)
    c = out2.pixelColor(128, 128)
    assert (c.red(), c.green(), c.blue()) == (0xE0, 0xA0, 0x00)
    # 缩放受限于 [1, 4]，越界与非法输入不抛异常
    stage.set_zoom(99)
    assert stage.zoom == 4.0
    stage.set_zoom(-5)
    assert stage.zoom == 1.0
    stage.set_zoom(float("nan"))
    assert stage.zoom == 1.0

    win = _make_win(qapp, root, "7d")
    try:
        items = [win.account_box.itemData(i) for i in range(win.account_box.count())]
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        # 通过裁剪对话框（滑块放大）生成头像并应用
        dlg = gui_app.AvatarCropDialog(img, win)
        dlg.zoom_slider.setValue(200)
        assert abs(dlg.stage.zoom - 2.0) < 1e-6
        dlg._accept()
        result = dlg.result_image()
        assert result is not None and result.size() == QSize(256, 256)
        assert win.apply_avatar_image(result, ACCT_B) is True
        _settle(qapp)
        assert win.avatar_btn.has_custom_image() is True
        assert win.settings.avatar.has_custom_image() is True
        cfg = gui_app._config_dir()
        saved = json.loads((cfg / "settings.json").read_text(encoding="utf-8"))
        fname = saved["avatars"][ACCT_B]
        assert (cfg / "avatars" / fname).is_file()
        assert not any(root.rglob("*.png")), "头像不得写入只读数据源"
        # 切到账号 A（没有自定义头像）：回退首字/默认，不再显示 B 的图片
        win.account_box.setCurrentIndex(items.index(ACCT_A))
        _settle(qapp)
        assert win.avatar_btn.has_custom_image() is False
        assert win.avatar_btn.avatar_glyph() == NICK_A[:1]
        # 切回 B：自定义头像仍在
        win.account_box.setCurrentIndex(items.index(ACCT_B))
        _settle(qapp)
        assert win.avatar_btn.has_custom_image() is True
        # 新窗口读取已持久化头像
        win2 = _make_win(qapp, root, "7d", ACCT_B)
        try:
            assert win2.avatar_btn.has_custom_image() is True
        finally:
            win2.close()
            qapp.processEvents()
        # 损坏的图片引用（文件被删）安全回退
        (cfg / "avatars" / fname).unlink()
        assert gui_app.avatar_image_for(ACCT_B) is None
    finally:
        win.close()
        qapp.processEvents()


def test_avatar_save_rejects_bad_inputs(tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("WORKBUDDY_TOKEN_COST_CONFIG_DIR", str(tmp_path / "cfg"))
        assert gui_app.avatar_save(ACCT_A, None) is False
        assert gui_app.avatar_save(ACCT_A, QImage()) is False
        img = QImage(16, 16, QImage.Format_ARGB32)
        img.fill(QColor("#123456"))
        assert gui_app.avatar_save(ACCT_A, img) is True
        got = gui_app.avatar_image_for(ACCT_A)
        assert got is not None and got.width() == 16
        assert gui_app.avatar_image_for("not-exist") is None
        # 配置里的头像文件名做路径穿越防护
        (tmp_path / "cfg" / "settings.json").write_text(json.dumps(
            {"avatars": {ACCT_B: "../evil.png"}}), encoding="utf-8")
        assert gui_app.load_prefs()["avatars"] == {}
