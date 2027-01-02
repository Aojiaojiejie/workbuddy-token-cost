"""V7.0.0 回归：使用总时长（会话事件区间并集）、24h 子窗口分模型查阅、主图默认 Tokens 柱状图。"""
from __future__ import annotations

import json
import os
import pathlib
import sqlite3
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import _usage, _write, wait_until  # noqa: E402
from test_v60 import (  # noqa: E402
    ACCT_A, ACCT_B, MODELS_JSON, _REAL_WINDOW24_BOUNDS, _build_window_root, _ctx_of,
    _make_win, _settle, _truth_entries, _ts_floor_minute,
)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


def _ms(y, mo, d, h, mi, s=0):
    return int(datetime(y, mo, d, h, mi, s, tzinfo=core.CN_TZ).timestamp() * 1000)


def _call(ts_ms, cid):
    return {"type": "function_call", "timestamp": ts_ms, "callId": cid}


def _result(ts_ms, cid):
    return {"type": "function_call_result", "timestamp": ts_ms, "callId": cid}


def _write_sub(root, sid, sub_id, rows):
    folder = root / "projects" / "p" / sid / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"agent-{sub_id}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")


def _write_accounts_db(root, rows):
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root / "workbuddy.db")
    db.execute("create table sessions (id text, title text, custom_title text, model text,"
               " status text, created_at int, updated_at int, user_id text)")
    db.executemany("insert into sessions values (?,?,'','','',0,0,?)", rows)
    db.commit()
    db.close()


def _duration_root(root):
    """两日合成数据：工具区间 20 分钟整段 + 子 agent 桥接 + 并行会话去重。"""
    root.mkdir(parents=True, exist_ok=True)
    _write(root, "s1", [
        {"type": "ai-title", "content": "时长测试"},
        _usage(_ms(2026, 12, 20, 9, 0, 0), "d1a", credit=1),
        _call(_ms(2026, 12, 20, 9, 1, 0), "c1"),
        _result(_ms(2026, 12, 20, 9, 21, 0), "c1"),
        _usage(_ms(2026, 12, 21, 14, 10, 0), "d3a", credit=1),
        _usage(_ms(2026, 12, 21, 14, 12, 0), "d3b", credit=1),
    ])
    _write_sub(root, "s1", "s1", [
        _usage(_ms(2026, 12, 20, 9, 25, 0), "d1sub", credit=1),
    ])
    _write(root, "s2", [
        _usage(_ms(2026, 12, 20, 9, 10, 0), "d2a", credit=1),
        _usage(_ms(2026, 12, 20, 9, 14, 0), "d2b", credit=1),
    ])


# ---------------------------------------------------------------- 需求 1：事件区间口径核心规则
def test_usage_intervals_event_and_tool_truth(tmp_path):
    root = tmp_path / "core"
    t = lambda h, mi, s=0: _ms(2026, 12, 20, h, mi, s)
    _write(root, "s1", [
        # 元数据记录带有效时间戳也不计入活动事件
        {"type": "session-meta", "timestamp": t(0, 0)},
        {"type": "file-history-snapshot", "timestamp": t(1, 0)},
        {"type": "ai-title", "timestamp": t(2, 0), "content": "标题"},
        # 09:00:00 与 09:05:00 恰好间隔 300 秒 → 连成 [09:00, 09:05]（300s）
        _usage(t(9, 0), "u1", credit=1),
        {"type": "reasoning", "timestamp": t(9, 5)},
        # 09:10:01 距上一事件 301 秒 → 断开，单独一个零长度时间点
        _usage(t(9, 10, 1), "u2", credit=1),
        # 工具 call 10:00 → result 10:20 跨 20 分钟（>5 分钟）必须整段计入 1200s
        _call(t(10, 0), "c1"),
        _result(t(10, 20), "c1"),
        # 缺 result 的 call：只算活动时间点，不产生工具区间
        _call(t(11, 0), "c2"),
        # 孤立 result：忽略区间，但时间点仍算活动事件
        _result(t(12, 0), "orphan"),
        # 非 message 活动类型同样计入（13:00 → 13:09，各间隔 180s，540s）
        {"type": "acp-terminal-state", "timestamp": t(13, 0)},
        {"type": "context-usage", "timestamp": t(13, 3)},
        {"type": "turn-metrics", "timestamp": t(13, 6)},
        {"type": "resend-fork-notice", "timestamp": t(13, 9)},
        # 无 type 的普通记录也按有效时间戳计入（14:00 → 14:04，240s）
        {"timestamp": t(14, 0), "foo": "bar"},
        {"timestamp": t(14, 4), "foo": "baz"},
        # 无效时间戳（字符串/越界/bool）不计入
        {"type": "message", "timestamp": "2026-12-20T09:00:00"},
        {"type": "message", "timestamp": 123},
        {"type": "message", "timestamp": True},
        # 主会话 15:00 事件与子 agent 15:03/15:04/15:20 事件按合并后时间链桥接
        {"type": "message", "timestamp": t(15, 0)},
    ])
    _write_sub(root, "s1", "a1", [
        {"role": "user", "content": [{"text": "无时间戳头部"}]},
        _usage(t(15, 4), "sub1", credit=1),
        _call(t(15, 3), "sc1"),
        _result(t(15, 20), "sc1"),
    ])
    snap = core.collect(_ctx_of(root))
    assert core.USAGE_IDLE_GAP_SECONDS == 300
    exp = [
        (t(9, 0), t(9, 5)),
        (t(9, 10, 1), t(9, 10, 1)),
        (t(10, 0), t(10, 20)),
        (t(11, 0), t(11, 0)),
        (t(12, 0), t(12, 0)),
        (t(13, 0), t(13, 9)),
        (t(14, 0), t(14, 4)),
        (t(15, 0), t(15, 20)),
    ]
    assert snap.usage_intervals_by_session == {"s1": tuple(exp)}
    # 活动事件：主文件 14 条有效非元数据 + 子文件 3 条 = 17
    assert snap.usage_event_count_by_session_day["s1"] == {"2026-12-20": 17}
    assert snap.usage_tool_span_count_by_session_day["s1"] == {"2026-12-20": 2}

    rep = gui_app.build_usage_report(snap, ["2026-12-20"])
    ut = rep["usage_time"]
    assert ut == {
        "seconds": 300 + 1200 + 540 + 240 + 1200,
        "minutes": 58,
        "hours": 58 / 60.0,
        "text": "58 分钟",
        "segments": 8,
        "event_count": 17,
        "tool_spans": 2,
        "idle_gap_seconds": 300,
    }
    assert rep["totals"]["usage_seconds"] == 3480
    assert rep["totals"]["usage_minutes"] == 58
    assert rep["totals"]["usage_hours"] == pytest.approx(58 / 60.0)
    assert "usage_slots" not in rep["totals"]
    assert all("active_slots" not in d and "usage_minutes" not in d for d in rep["days"])
    assert "累计使用总时长 58 分钟" in gui_app.report_headline(rep)


def test_merge_usage_intervals_helper_boundaries():
    """会话内合并边界：恰好 300s 连接、301s 断开、工具区间重叠/相邻取并集。"""
    f = core._merge_usage_intervals
    assert f([], []) == ()
    assert f([1_000_000, 1_300_000], []) == ((1_000_000, 1_300_000),)
    assert f([1_000_000, 1_300_001], []) == (
        (1_000_000, 1_000_000), (1_300_001, 1_300_001))
    assert f([], [(0, 1_200_000)]) == ((0, 1_200_000),)
    assert f([3_000_000], [(0, 100), (100, 200), (150, 250)]) == (
        (0, 250), (3_000_000, 3_000_000))
    # 工具区间与事件区间重叠/相邻合并
    assert f([500, 600, 700], [(600, 4000)]) == ((500, 4000),)


def test_usage_report_clip_cross_midnight_and_keys(tmp_path):
    root = tmp_path / "midnight"
    t0 = _ms(2026, 12, 20, 23, 49, 0)
    t1 = _ms(2026, 12, 20, 23, 50, 0)
    t2 = _ms(2026, 12, 21, 0, 10, 0)
    _write(root, "s1", [
        _usage(t0, "m1", credit=1),
        _call(t1, "c1"),
        _result(t2, "c1"),
    ])
    snap = core.collect(_ctx_of(root))
    assert snap.usage_intervals_by_session == {"s1": ((t0, t2),)}
    assert snap.usage_event_count_by_session_day["s1"] == {
        "2026-12-20": 2, "2026-12-21": 1}
    assert snap.usage_tool_span_count_by_session_day["s1"] == {"2026-12-20": 1}

    both = gui_app.build_usage_report(snap, ["2026-12-20", "2026-12-21"])
    # 23:49→24:00（660s）+ 00:00→00:10（600s）= 1260s = 21 分钟，跨日相邻并集为 1 段
    assert both["usage_time"]["seconds"] == 1260
    assert both["usage_time"]["minutes"] == 21
    assert both["usage_time"]["text"] == "21 分钟"
    assert both["usage_time"]["segments"] == 1
    assert both["usage_time"]["event_count"] == 3
    assert both["usage_time"]["tool_spans"] == 1

    d1 = gui_app.build_usage_report(snap, ["2026-12-20"])
    assert d1["usage_time"]["seconds"] == 660
    assert d1["usage_time"]["minutes"] == 11 and d1["usage_time"]["text"] == "11 分钟"
    assert d1["usage_time"]["event_count"] == 2
    assert d1["usage_time"]["tool_spans"] == 1
    d2 = gui_app.build_usage_report(snap, ["2026-12-21"])
    assert d2["usage_time"]["seconds"] == 600
    assert d2["usage_time"]["minutes"] == 10 and d2["usage_time"]["text"] == "10 分钟"
    assert d2["usage_time"]["event_count"] == 1
    assert d2["usage_time"]["tool_spans"] == 0

    # 非连续日期只取对应天；重复 key 不重复计入；非法 key 跳过；无交集/空 keys → None
    gap_day = gui_app.build_usage_report(snap, ["2026-12-20", "2026-12-22"])
    assert gap_day["usage_time"]["minutes"] == 11
    dup = gui_app.build_usage_report(snap, ["2026-12-20", "2026-12-20"])
    assert dup["usage_time"]["minutes"] == 11
    with_bad = gui_app.build_usage_report(snap, ["bad-key", "2026-12-20"])
    assert with_bad["usage_time"]["minutes"] == 11
    assert gui_app.build_usage_report(snap, ["2001-01-01"])["usage_time"] is None
    assert gui_app.build_usage_report(snap, [])["usage_time"] is None
    assert gui_app.build_usage_report(snap, None)["usage_time"] is None
    assert gui_app.build_usage_report(snap, None)["totals"]["usage_minutes"] is None


def test_usage_duration_rounding_and_fmt(tmp_path):
    root = tmp_path / "round"
    _duration_root(root)
    snap = core.collect(_ctx_of(root))
    day1 = _ms(2026, 12, 20, 10, 0, 0)
    day2 = _ms(2026, 12, 21, 10, 0, 0)

    def dur(intervals):
        s = replace(snap, usage_intervals_by_session={"x": tuple(intervals)})
        return gui_app.build_usage_report(s, ["2026-12-20", "2026-12-21"])["usage_time"]

    # 先合计总秒数再四舍五入到分钟：29s→0，30s→1，89s→1，90s→2
    assert (dur([(day1, day1 + 29_000)])["seconds"],
            dur([(day1, day1 + 29_000)])["minutes"],
            dur([(day1, day1 + 29_000)])["text"]) == (29, 0, "0 分钟")
    assert dur([(day1, day1 + 30_000)])["minutes"] == 1
    assert dur([(day1, day1 + 89_000)])["minutes"] == 1
    assert dur([(day1, day1 + 90_000)])["minutes"] == 2
    # 同一天两个 20s 不重叠区间：先合计 40s 再进位 = 1 分钟（不是 0+0）
    u = dur([(day1, day1 + 20_000), (day1 + 3_600_000, day1 + 3_620_000)])
    assert (u["seconds"], u["minutes"], u["segments"]) == (40, 1, 2)
    # 跨两天各 20s：合计 40s → 1 分钟
    u2 = dur([(day1, day1 + 20_000), (day2, day2 + 20_000)])
    assert (u2["seconds"], u2["minutes"], u2["segments"]) == (40, 1, 2)

    fmt = gui_app.fmt_duration_minutes
    assert fmt(0) == "0 分钟"
    assert fmt(5) == "5 分钟"
    assert fmt(59) == "59 分钟"
    assert fmt(60) == "1 小时 0 分钟"
    assert fmt(61) == "1 小时 1 分钟"
    assert fmt(1440) == "1 天 0 小时 0 分钟"
    assert fmt(1441) == "1 天 0 小时 1 分钟"
    assert fmt(1535) == "1 天 1 小时 35 分钟"
    assert fmt(2205) == "1 天 12 小时 45 分钟"
    assert fmt(5085) == "3 天 12 小时 45 分钟"
    for bad in (None, "abc", "", float("nan"), float("inf"), float("-inf")):
        assert fmt(bad) == "—"
    assert fmt(-5) == "0 分钟"


# ---------------------------------------------------------------- 账号投影 / 隔离 / 旧快照 / 畸形值
def test_usage_intervals_account_projection_and_isolation(tmp_path):
    root = tmp_path / "acct"
    _write_accounts_db(root, [
        ("sa", "账号A 任务", ACCT_A), ("sb", "账号B 任务", ACCT_B),
        ("su", "未归属任务", None), ("se", "仅事件任务", ACCT_A)])
    _write(root, "sa", [
        _usage(_ms(2026, 12, 20, 9, 0, 0), "sa1", credit=1),
        _call(_ms(2026, 12, 20, 9, 1, 0), "ca1"),
        _result(_ms(2026, 12, 20, 9, 10, 0), "ca1"),
    ])
    _write_sub(root, "sa", "a1", [
        _usage(_ms(2026, 12, 20, 9, 15, 0), "sa2", credit=1)])
    _write(root, "sb", [
        _usage(_ms(2026, 12, 20, 9, 5, 0), "sb1", credit=1),
        _usage(_ms(2026, 12, 20, 9, 10, 0), "sb2", credit=1),
    ])
    _write_sub(root, "sb", "b1", [
        _usage(_ms(2026, 12, 20, 9, 12, 0), "sb3", credit=1)])
    _write(root, "su", [
        _usage(_ms(2026, 12, 20, 10, 0, 0), "su1", credit=1),
        _usage(_ms(2026, 12, 20, 10, 2, 0), "su2", credit=1),
    ])
    # 无任何 token 用量记录、仅有工具调用事件的会话：仍须计入使用时长并按账号归属投影
    _write(root, "se", [
        _call(_ms(2026, 12, 20, 11, 0, 0), "ce1"),
        _result(_ms(2026, 12, 20, 11, 10, 0), "ce1"),
    ])
    snap = core.collect(_ctx_of(root))
    t = lambda h, mi: _ms(2026, 12, 20, h, mi, 0)
    assert snap.usage_intervals_by_session == {
        "sa": ((t(9, 0), t(9, 15)),),
        "sb": ((t(9, 5), t(9, 12)),),
        "su": ((t(10, 0), t(10, 2)),),
        "se": ((t(11, 0), t(11, 10)),),
    }
    # 无用量会话不进入 rows，但账号归属与区间仍被记录
    assert "se" not in {r["sid"] for r in snap.rows}
    assert snap.usage_account_by_session == {
        "sa": ACCT_A, "sb": ACCT_B, "su": "", "se": ACCT_A}
    # 子 agent 事件与工具区间归属父会话
    assert snap.usage_event_count_by_session_day == {
        "sa": {"2026-12-20": 4}, "sb": {"2026-12-20": 3},
        "su": {"2026-12-20": 2}, "se": {"2026-12-20": 2}}
    assert snap.usage_tool_span_count_by_session_day == {
        "sa": {"2026-12-20": 1}, "sb": {}, "su": {}, "se": {"2026-12-20": 1}}

    keys = ["2026-12-20"]
    full = gui_app.build_usage_report(snap, keys)
    # 全局墙钟并集：sa 09:00–09:15（900s，覆盖 sb 的 09:05–09:12）+ su 10:00–10:02（120s）
    # + 无用量会话 se 11:00–11:10（600s）
    assert full["usage_time"]["seconds"] == 1620
    assert full["usage_time"]["minutes"] == 27
    assert full["usage_time"]["text"] == "27 分钟"
    assert full["usage_time"]["segments"] == 3
    assert full["usage_time"]["event_count"] == 11
    assert full["usage_time"]["tool_spans"] == 2

    proj_a = core.project_account_snapshot(snap, ACCT_A)
    proj_b = core.project_account_snapshot(snap, ACCT_B)
    proj_u = core.project_account_snapshot(snap, core.UNASSIGNED_ACCOUNT)
    assert set(proj_a.usage_intervals_by_session) == {"sa", "se"}
    assert set(proj_b.usage_intervals_by_session) == {"sb"}
    assert set(proj_u.usage_intervals_by_session) == {"su"}
    rep_a = gui_app.build_usage_report(proj_a, keys)
    rep_b = gui_app.build_usage_report(proj_b, keys)
    rep_u = gui_app.build_usage_report(proj_u, keys)
    assert (rep_a["usage_time"]["seconds"], rep_a["usage_time"]["minutes"],
            rep_a["usage_time"]["segments"], rep_a["usage_time"]["event_count"],
            rep_a["usage_time"]["tool_spans"]) == (1500, 25, 2, 6, 2)
    assert (rep_b["usage_time"]["seconds"], rep_b["usage_time"]["minutes"],
            rep_b["usage_time"]["event_count"], rep_b["usage_time"]["tool_spans"]) == (420, 7, 3, 0)
    assert (rep_u["usage_time"]["seconds"], rep_u["usage_time"]["minutes"],
            rep_u["usage_time"]["event_count"], rep_u["usage_time"]["tool_spans"]) == (120, 2, 2, 0)
    assert rep_a["usage_time"]["hours"] == pytest.approx(25 / 60.0)

    # 深拷贝隔离：改投影结果不影响源快照与其它账号投影
    orig_a_iv = snap.usage_intervals_by_session["sa"]
    proj_a.usage_intervals_by_session["sa"] = ((0, 0),)
    assert snap.usage_intervals_by_session["sa"] == orig_a_iv
    proj_a.usage_event_count_by_session_day["sa"]["2026-12-20"] = 999
    assert snap.usage_event_count_by_session_day["sa"]["2026-12-20"] == 4
    proj_a.usage_tool_span_count_by_session_day["sa"].clear()
    assert snap.usage_tool_span_count_by_session_day["sa"]["2026-12-20"] == 1
    proj_a.usage_account_by_session["se"] = "tampered"
    assert snap.usage_account_by_session["se"] == ACCT_A
    assert proj_b.usage_event_count_by_session_day["sb"]["2026-12-20"] == 3

    assert core.project_account_snapshot(snap, "") is snap
    assert core.project_account_snapshot(snap, "*") is snap
    nobody = core.project_account_snapshot(snap, "no-such-account")
    assert nobody.usage_intervals_by_session == {}
    assert gui_app.build_usage_report(nobody, keys)["usage_time"] is None


def test_usage_report_kpi_card_legacy_placeholder_and_headline(qapp, tmp_path):
    root = tmp_path / "dur"
    _duration_root(root)
    snap = core.collect(_ctx_of(root))
    keys = ["2026-12-20", "2026-12-21"]
    rep = gui_app.build_usage_report(snap, keys)
    # s1 第一天 09:00–09:25（1500s，含 20 分钟工具区间 + 子 agent 桥接）+
    # 第二天 14:10–14:12（120s）；s2 并行区间落在 s1 内被墙钟去重
    assert rep["usage_time"]["seconds"] == 1620
    assert rep["usage_time"]["minutes"] == 27
    assert rep["usage_time"]["text"] == "27 分钟"
    assert rep["usage_time"]["segments"] == 2
    assert rep["usage_time"]["event_count"] == 8
    assert rep["usage_time"]["tool_spans"] == 1
    assert rep["usage_time"]["idle_gap_seconds"] == core.USAGE_IDLE_GAP_SECONDS == 300
    assert set(rep["usage_time"]) == {
        "seconds", "minutes", "hours", "text", "segments",
        "event_count", "tool_spans", "idle_gap_seconds"}

    rw = gui_app.UsageReportWindow(None, rep)
    try:
        assert len(rw.kpi_cards) == 6
        card = rw.kpi_cards[5]
        assert card.value.text().find("27 分钟") >= 0
        assert "工具执行整段计入 · 活动间隔≤5分钟合并 · 跨会话去重" in card.sub.text()
        assert "工具执行整段计入 · 活动间隔≤5分钟合并 · 跨会话去重" in card.sub.toolTip()
        assert "四舍五入到分钟" in card.sub.toolTip()
        assert "1 条工具区间" in card.sub.toolTip()
        assert "最长连续使用" in rw.awards
        labels = [lbl.text() for lbl in rw.findChildren(gui_app.QLabel)]
        assert any("使用总时长" == t for t in labels)
        assert any("使用总时长 = 会话活动事件与工具调用区间合并后的墙钟时长" in t
                   for t in labels)
        assert any("按 call→result 整段计入" in t and "跨会话/子 agent 去重" in t
                   and "四舍五入到分钟" in t for t in labels)
        assert any("累计使用总时长 27 分钟" in t for t in labels)
        assert not rw.grab().isNull()
    finally:
        rw.close()
        qapp.processEvents()

    # 旧快照：字段为空 → None / —，不伪造 0
    legacy = gui_app.build_usage_report(
        replace(snap, usage_intervals_by_session={},
                usage_event_count_by_session_day={},
                usage_tool_span_count_by_session_day={}), keys)
    assert legacy["usage_time"] is None
    assert legacy["totals"]["usage_seconds"] is None
    assert legacy["totals"]["usage_minutes"] is None
    assert legacy["totals"]["usage_hours"] is None
    assert "累计使用总时长" not in gui_app.report_headline(legacy)
    # 完全缺字段的旧对象（无 usage_intervals_by_session 属性）
    old_obj = SimpleNamespace(
        day_bounds=snap.day_bounds, daily_total=snap.daily_total,
        hourly_total_by_day=snap.hourly_total_by_day,
        model_daily_total=snap.model_daily_total, model_hourly_by_day=snap.model_hourly_by_day,
        account="")
    old_rep = gui_app.build_usage_report(old_obj, keys)
    assert old_rep["usage_time"] is None and old_rep["totals"]["usage_minutes"] is None

    rw2 = gui_app.UsageReportWindow(None, legacy)
    try:
        assert "—" in rw2.kpi_cards[5].value.text()
        assert "缺少会话事件区间留档" in rw2.kpi_cards[5].sub.toolTip()
    finally:
        rw2.close()
        qapp.processEvents()


def test_usage_malformed_snapshot_values_ignored(qapp, tmp_path, monkeypatch):
    """L1 回归：畸形区间/计数/模型留档值被忽略，不抛异常；24h 模型下拉同样容错。"""
    root = tmp_path / "dur"
    _duration_root(root)
    snap = core.collect(_ctx_of(root))
    keys = ["2026-12-20", "2026-12-21"]
    t0 = _ms(2026, 12, 20, 10, 0, 0)
    bad = replace(
        snap,
        usage_intervals_by_session={
            "ok": ((t0, t0 + 60_000),),
            "bad_container": "not-a-sequence",
            "none": None,
            "bad_items": [
                "x", [1], [1, 2, 3], [True, t0], [t0, True], [5.5, 6.5], ["a", "b"],
                [10, 5], [-1, 10], [None, 10], {"s": 1, "e": 2}, [t0, t0 + 120_000],
            ],
        },
        usage_event_count_by_session_day={
            "ok": {"2026-12-20": 3, "2026-12-21": "x"},
            "bad": {"2026-12-20": float("inf")},
            "listy": [1, 2, 3],
            "none": None,
            "nested": {"2026-12-20": [1], "2026-12-21": True},
        },
        usage_tool_span_count_by_session_day={
            "ok": {"2026-12-20": 2.0, "2026-12-21": True},
            "bad": {"2026-12-20": [1]},
        },
    )
    rep = gui_app.build_usage_report(bad, keys)
    assert rep["usage_time"]["seconds"] == 120
    assert rep["usage_time"]["minutes"] == 2
    assert rep["usage_time"]["text"] == "2 分钟"
    assert rep["usage_time"]["event_count"] == 3
    assert rep["usage_time"]["tool_spans"] == 2

    assert gui_app.build_usage_report(
        replace(snap, usage_intervals_by_session=["not", "dict"]), keys)["usage_time"] is None
    assert gui_app.build_usage_report(
        replace(snap, usage_intervals_by_session=None), keys)["usage_time"] is None
    only_bad = replace(snap, usage_intervals_by_session={"x": [["a", "b"], [5, 1], None]})
    assert gui_app.build_usage_report(only_bad, keys)["usage_time"] is None
    # 区间合法但计数容器畸形 → 计数按 0 处理，不抛异常
    malformed_counts = replace(
        snap,
        usage_intervals_by_session={"ok": ((t0, t0 + 60_000),)},
        usage_event_count_by_session_day=["not", "dict"],
        usage_tool_span_count_by_session_day={"ok": "x"})
    rep2 = gui_app.build_usage_report(malformed_counts, keys)
    assert rep2["usage_time"]["event_count"] == 0
    assert rep2["usage_time"]["tool_spans"] == 0

    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    wroot = tmp_path / "wb"
    _build_window_root(wroot, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, wroot, "7d")
    try:
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        saved = w.snap
        w.snap = replace(saved, model_hourly_by_day={
            "bad": [1, 2],
            "odd": {"2026-01-01": {"0": {"all_requests": "x", "all_tokens": None}}},
            "good": "notdict",
        })
        w.model_filter = ""
        w._sync_model_options()
        labels = [w.model_box.itemText(i) for i in range(w.model_box.count())]
        assert labels == [gui_app.MODEL_FILTER_ALL]
        w.snap = saved
        w._sync_model_options()
        assert w.model_box.count() > 1
        w.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_usage_event_cache_warm_refresh_and_changed_file(monkeypatch, tmp_path):
    """性能约束：热刷新零文件重读；文件变化后只重读变化文件并更新区间。"""
    root = tmp_path / "cache"
    t0 = _ms(2026, 12, 20, 10, 0, 0)
    _write(root, "s1", [
        _usage(t0, "c1", credit=1),
        _usage(t0 + 60_000, "c2", credit=1),
    ])
    opened = []
    orig_open = pathlib.Path.open

    def counting_open(self, mode="r", *args, **kwargs):
        if str(self).startswith(str(root)) and str(self).endswith(".jsonl"):
            opened.append(str(self))
        return orig_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", counting_open)
    ctx = _ctx_of(root)
    snap1 = core.collect(ctx)
    assert len(opened) == 1
    assert snap1.usage_intervals_by_session == {"s1": ((t0, t0 + 60_000),)}
    assert "s1" in core._USAGE_MERGE_CACHE

    opened.clear()
    snap2 = core.collect(ctx)
    assert opened == []
    assert snap2.usage_intervals_by_session == snap1.usage_intervals_by_session
    assert snap2.usage_event_count_by_session_day == snap1.usage_event_count_by_session_day

    # 追加一条 10 分钟后的活动事件：只重读变化的主文件，且区间更新
    _write(root, "s1", [
        _usage(t0, "c1", credit=1),
        _usage(t0 + 60_000, "c2", credit=1),
        _usage(t0 + 10 * 60_000, "c3", credit=1),
    ])
    opened.clear()
    snap3 = core.collect(ctx)
    assert len(opened) == 1
    assert snap3.usage_intervals_by_session == {
        "s1": ((t0, t0 + 60_000), (t0 + 600_000, t0 + 600_000))}
    assert snap3.usage_event_count_by_session_day["s1"] == {"2026-12-20": 3}


# ---------------------------------------------------------------- 需求 2/3：24h 分模型 + 默认 Tokens
def test_window24_model_switch_truth_and_tokens_default(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb"
    entries, start, end, b = _build_window_root(root, anchor)
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        truth_all = _truth_entries(tmp_path, entries, start, end)
        truth_glm = _truth_entries(tmp_path, entries, start, end, model_filter="glm-5.3-flash")
        truth_hy = _truth_entries(tmp_path, entries, start, end, model_filter="hy4.1-flash")
        truth_ds = _truth_entries(tmp_path, entries, start, end, model_filter="deepseek-flash")

        # ---- 主图默认 Tokens 柱状图，tokens 在前、消费第二
        assert w.metric_key == "tokens"
        assert w.metric_seg._keys == ["tokens", "cost", "requests", "credits"]
        assert [btn.text() for btn in w.metric_seg._buttons] == ["Tokens", "消费", "请求", "积分"]
        assert w.chart_title.text() == "Tokens"
        assert w.chart._style == "bar"
        assert w.chart._color.name() == QColor(gui_app.SKY).name()
        assert w.model_filter == ""
        assert abs(sum(p["value"] for p in w.chart._points)
                   - truth_all.total["all_tokens"]) < 1e-6
        assert w._agg()["all_requests"] == truth_all.total["all_requests"]
        assert abs(w._agg()["cost"] - truth_all.total["cost"]) < 1e-9
        # 主窗口/详情/价格窗口仍保持消费在前的全局指标定义
        assert [k for k, _ in gui_app.METRICS] == ["cost", "requests", "tokens", "credits"]

        # 切到消费第二项仍按柱状图展示
        w._on_metric("cost")
        assert w.chart_title.text() == "消费金额（CNY）"
        assert w.chart._style == "bar"
        assert w.chart._color.name() == QColor(gui_app.ORANGE).name()
        assert abs(sum(p["value"] for p in w.chart._points)
                   - truth_all.total["cost"]) < 1e-9
        w._on_metric("tokens")

        # ---- 模型下拉列出窗口内有记录的模型
        labels = [w.model_box.itemText(i) for i in range(w.model_box.count())]
        assert labels[0] == gui_app.MODEL_FILTER_ALL
        for m in ("deepseek-flash", "glm-5.3-flash", "hy4.1-flash"):
            assert m in labels, labels

        # ---- 切到 glm-5.3-flash：不重采集，KPI/主图/分时/任务全部按该模型
        snap0 = w.snap
        round0 = win._round_no
        full_req = win.full_snap.total["all_requests"]
        w.model_box.setCurrentText("glm-5.3-flash")
        _settle(qapp)
        assert w.model_filter == "glm-5.3-flash"
        assert w.snap is snap0 and win._round_no == round0
        assert win.full_snap.total["all_requests"] == full_req
        assert "模型 glm-5.3-flash" in w.meta_label.text()
        assert w._agg()["all_requests"] == truth_glm.total["all_requests"] == 1
        assert abs(w._agg()["cost"] - truth_glm.total["cost"]) < 1e-9
        assert w._agg()["wb_requests"] == truth_glm.total["wb_requests"]
        assert w._agg()["api_requests"] == truth_glm.total["api_requests"]
        assert abs(w._agg()["wb_credit"] - truth_glm.total["wb_credit"]) < 1e-9
        assert abs(sum(p["value"] for p in w.chart._points)
                   - truth_glm.total["all_tokens"]) < 1e-6
        nonzero = [i for i, p in enumerate(w.chart._points) if p["value"] > 0]
        assert nonzero == [100]
        # 分时区间表只剩该模型有数据的槽位
        assert w.table.rowCount() == 1
        assert w.table.item(0, 0).text() == w._tips[100]
        assert w.table.item(0, 1).text() == "1"
        assert w.table.item(0, 4).text() == fmt_tokens(truth_glm.total["all_tokens"])
        assert float(w.table.item(0, 6).text()) == pytest.approx(truth_glm.total["cost"], abs=1e-4)
        assert float(w.table.item(0, 5).text()) == pytest.approx(truth_glm.total["wb_credit"], abs=0.05)
        # 任务明细表：仅含该模型的任务，模型列显示模型名
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 1).text() == "账号A 任务"
        assert w.table.item(0, 2).text() == gui_app.short_model("glm-5.3-flash")
        assert w.table.item(0, 4).text() == "1"
        assert w.table.item(0, 8).text() == fmt_tokens(truth_glm.total["all_tokens"])
        assert float(w.table.item(0, 10).text()) == pytest.approx(truth_glm.total["cost"], abs=1e-4)
        # 模型视图下切到消费指标
        w._on_metric("cost")
        assert w.chart_title.text() == "消费金额（CNY）"
        assert abs(sum(p["value"] for p in w.chart._points) - truth_glm.total["cost"]) < 1e-9
        w._on_metric("tokens")

        # ---- 切到未定价模型：分时表/任务表标「未定价」，KPI 标注含未定价调用
        w.model_box.setCurrentText("hy4.1-flash")
        _settle(qapp)
        assert w.model_filter == "hy4.1-flash"
        assert w._agg()["all_requests"] == truth_hy.total["all_requests"] == 1
        assert w._agg()["cost"] == 0.0
        assert "含未定价调用" in w.k_cost.sub.text()
        assert abs(sum(p["value"] for p in w.chart._points)
                   - truth_hy.total["all_tokens"]) < 1e-6
        assert w.table.rowCount() == 1 and w.table.item(0, 10).text() == "未定价"
        w._on_table_mode("slots")
        _settle(qapp)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 0).text() == w._tips[200]
        assert w.table.item(0, 1).text() == "1"
        assert w.table.item(0, 6).text() == "未定价"
        w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["wb"])
        _settle(qapp)
        assert w.cost_scope == "wb" and w.model_filter == "hy4.1-flash"
        assert w.table.rowCount() == 1 and w.table.item(0, 6).text() == "未定价"
        w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["all"])
        _settle(qapp)

        # ---- 切回已计价多模型 deepseek-flash：平台/自付口径与真值一致
        w.model_box.setCurrentText("deepseek-flash")
        _settle(qapp)
        assert w._agg()["all_requests"] == truth_ds.total["all_requests"]
        assert w._agg()["wb_requests"] == truth_ds.total["wb_requests"]
        assert w._agg()["api_requests"] == truth_ds.total["api_requests"]
        assert abs(w._agg()["cost"] - truth_ds.total["cost"]) < 1e-9
        assert abs(w._agg()["cost_api"] - truth_ds.total["cost_api"]) < 1e-9
        w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["api"])
        _settle(qapp)
        assert w.cost_scope == "api"
        assert gui_app.fmt_money(truth_ds.total["cost_api"]) in w.k_cost.value.text()
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.rowCount() == len([r for r in truth_ds.rows if r["api_requests"]])
        w.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["all"])
        _settle(qapp)
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.rowCount() == len([r for r in truth_ds.rows if r["all_requests"]])
        total_req = sum(int(w.table.item(i, 4).text().replace(",", ""))
                        for i in range(w.table.rowCount()))
        assert total_req == truth_ds.total["all_requests"]

        # ---- 本地部署模型：有真实用量但成本 ¥0，不标「未定价」
        w.model_box.setCurrentText("qwen4-35b-a3b")
        _settle(qapp)
        assert w.model_filter == "qwen4-35b-a3b"
        assert w._agg()["all_requests"] == 1 and w._agg()["cost"] == 0.0
        assert "含未定价调用" not in w.k_cost.sub.text()
        w._on_table_mode("slots")
        _settle(qapp)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 0).text() == w._tips[286]
        assert w.table.item(0, 6).text() == "0.0000"
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 1).text() == "账号B 任务"
        assert w.table.item(0, 10).text() == "0.0000"

        # ---- 切回全部模型：与整窗真值一致，且全程未重采集
        w.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        _settle(qapp)
        assert w.model_filter == "" and "全部模型" in w.meta_label.text()
        assert w._agg()["all_requests"] == truth_all.total["all_requests"]
        assert abs(w._agg()["cost"] - truth_all.total["cost"]) < 1e-9
        assert w.snap is snap0 and win._round_no == round0
        w.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_window24_model_initial_selection_and_absent_model_empty_state(qapp, tmp_path, monkeypatch):
    anchor = _ts_floor_minute(datetime.now(core.CN_TZ))
    root = tmp_path / "wb2"
    entries, start, end, b = _build_window_root(root, anchor)
    # 窗口外另有一个模型（kimi-k3.2-flash），主界面能选中但 24h 窗口内没有记录
    _write(root, "sc", [
        {"type": "ai-title", "content": "窗口外旧记录"},
        _usage(start - 26 * 3600 * 1000, "k1", "kimi-k3.2-flash", 100_000, 0, 1_000, credit=1),
    ])
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms",
                        lambda *a, **k: _REAL_WINDOW24_BOUNDS(anchor))
    win = _make_win(qapp, root, "7d")
    try:
        truth_all = _truth_entries(tmp_path, entries, start, end)
        # 主界面选中模型 → 24h 窗口默认沿用该模型
        win.model_box.setCurrentText("glm-5.3-flash")
        _settle(qapp)
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        assert w.model_filter == "glm-5.3-flash"
        assert w.model_box.currentText() == "glm-5.3-flash"
        assert "模型 glm-5.3-flash" in w.meta_label.text()
        w.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        _settle(qapp)
        assert w._agg()["all_requests"] == truth_all.total["all_requests"]
        w.close()
        _settle(qapp)

        # 主界面选中窗口内无记录的模型：保留该选项、显示空态，仍可切回其他模型
        win.model_box.setCurrentText("kimi-k3.2-flash")
        _settle(qapp)
        w2 = win.open_window24()
        assert wait_until(qapp, lambda: w2.snap is not None, 12.0)
        assert w2.model_filter == "kimi-k3.2-flash"
        labels = [w2.model_box.itemText(i) for i in range(w2.model_box.count())]
        assert "kimi-k3.2-flash" in labels and "glm-5.3-flash" in labels
        assert w2.model_box.currentText() == "kimi-k3.2-flash"
        assert "模型 kimi-k3.2-flash" in w2.meta_label.text()
        assert w2._agg()["all_requests"] == 0
        assert all(p["value"] == 0 for p in w2.chart._points)
        assert w2.table.rowCount() == 0
        w2._on_table_mode("tasks")
        _settle(qapp)
        assert w2.table.rowCount() == 0
        w2.model_box.setCurrentText("deepseek-flash")
        _settle(qapp)
        assert w2.model_filter == "deepseek-flash" and w2._agg()["all_requests"] > 0
        w2.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        _settle(qapp)
        assert w2._agg()["all_requests"] == truth_all.total["all_requests"]
        w2.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def fmt_tokens(v):
    return gui_app.fmt_tokens(v)


def test_window24_model_view_cross_midnight_slot_merges_both_days(qapp, tmp_path, monkeypatch):
    """跨午夜槽位在模型视图下也要合并两天的模型桶（窗口 23:57 起，两条记录分属两天同一槽位）。"""
    start_dt = datetime(2026, 12, 25, 23, 57, 0, tzinfo=core.CN_TZ)
    start = int(start_dt.timestamp() * 1000)
    end = start + core.WINDOW24_SPAN_MS
    b = core.WINDOW24_BUCKET_MS
    root = tmp_path / "mid"
    root.mkdir(parents=True)
    (root / "models.json").write_text(json.dumps(MODELS_JSON), encoding="utf-8")
    t_d1 = int(datetime(2026, 12, 25, 23, 58, 30, tzinfo=core.CN_TZ).timestamp() * 1000)
    t_d2 = int(datetime(2026, 12, 26, 0, 1, 30, tzinfo=core.CN_TZ).timestamp() * 1000)
    _write(root, "sa", [
        {"type": "ai-title", "content": "跨午夜"},
        _usage(t_d1, "m1", "deepseek-v4.1-flash", 100_000, 0, 1_000, credit=1),
        _usage(t_d2, "m2", "deepseek-v4.1-flash", 200_000, 0, 2_000, credit=2),
        _usage(t_d2 - 1_000, "g1", "glm-5.3-flash", 50_000, 0, 5_000, credit=1),
    ])
    # main window 用 today 预设时不会显示 2026-12 的旧数据，但 full_snap 仍包含它们
    monkeypatch.setattr(gui_app.core, "window24_bounds_ms", lambda *a, **k: (start, end, b))
    win = _make_win(qapp, root, "all")
    try:
        w = win.open_window24()
        assert wait_until(qapp, lambda: w.snap is not None, 12.0)
        assert len(w._slots) == 288
        # 默认全部模型：槽 0 合并两天共 3 条
        assert w._agg()["all_requests"] == 3
        w.model_box.setCurrentText("deepseek-flash")
        _settle(qapp)
        assert w.model_filter == "deepseek-flash"
        assert w._agg()["all_requests"] == 2
        assert w._agg()["all_tokens"] == 303_000
        nonzero = [(i, p["value"]) for i, p in enumerate(w.chart._points) if p["value"] > 0]
        assert nonzero == [(0, 303_000)]
        assert w.table.rowCount() == 1
        assert w.table.item(0, 1).text() == "2"
        assert w.table.item(0, 4).text() == "303.0K"
        w._on_table_mode("tasks")
        _settle(qapp)
        assert w.table.rowCount() == 1
        assert w.table.item(0, 4).text() == "2"
        assert w.table.item(0, 8).text() == "303.0K"
        w.model_box.setCurrentText("glm-5.3-flash")
        _settle(qapp)
        assert w._agg()["all_requests"] == 1
        assert w._agg()["all_tokens"] == 55_000
        w.close()
        _settle(qapp)
    finally:
        win.close()
        qapp.processEvents()


def test_usage_report_kpi_long_duration_not_clipped_at_min_width(qapp, tmp_path):
    """M1 回归：报告最小宽度 1010 下，使用总时长各种长文案都按实际可用宽度缩字号，不得硬裁。"""
    root = tmp_path / "dur"
    _duration_root(root)
    snap = core.collect(_ctx_of(root))
    rep = gui_app.build_usage_report(snap, ["2026-12-20", "2026-12-21"])
    rw = gui_app.UsageReportWindow(None, rep)
    try:
        # 离屏平台屏幕较小，窗口最小宽会退到 780；显式固定到常规最小宽 1010 验证
        rw.setMinimumWidth(1010)
        rw.resize(1010, rw.minimumHeight())
        rw.show()
        _settle(qapp)
        assert rw.width() == 1010
        card = rw.kpi_cards[5]
        for text in ("1 小时 35 分钟", "23 小时 59 分钟", "3 天 12 小时 45 分钟",
                     "12 天 23 小时 59 分钟", "999 天 23 小时 59 分钟"):
            card.set_value(text, "", "最小宽度不裁切测试")
            _settle(qapp)
            assert text in card.value.text()
            assert card.value.sizeHint().width() <= card.value.width() + 1, (
                text, card._value_size, card.value.sizeHint().width(), card.value.width())
        # 空间充足时常规短文案保持 21px 原字号，不无故缩小
        wide = gui_app.KpiCard("使用总时长", gui_app.ORANGE_2, compact=True)
        wide.resize(360, 94)
        wide.show()
        _settle(qapp)
        wide.set_value("15 分钟", "", "")
        _settle(qapp)
        assert wide._value_size == 21
        wide.close()
    finally:
        rw.close()
        qapp.processEvents()
