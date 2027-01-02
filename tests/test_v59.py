"""V5.9.0：多账号会话隔离视图（账号 / 金额口径 / 模型均为展开列表）回归。"""
from __future__ import annotations

import copy
import csv
import json
import os
import shutil
import sqlite3
import sys
import time
from collections import Counter
from datetime import timedelta
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QComboBox  # noqa: E402

import gui_app  # noqa: E402
import token_cost as core  # noqa: E402
from test_model_view import (  # noqa: E402
    _ctx, _opts, _today, _ts, _usage, _write, wait_until,
)

ACCT_A = "11111111-1111-4111-8111-111111111111"
ACCT_B = "22222222-2222-4222-8222-222222222222"
NICK_A = "138****0001"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(gui_app.qss())
    yield app


def _build_accounts_root(root, *, with_labels=True):
    """三个账号桶：A（当前登录，2 会话 + 1 子 agent）、B（历史，1 会话）、未归属（1 会话）。"""
    root.mkdir(parents=True, exist_ok=True)
    today = _today()
    yday = today - timedelta(days=1)
    db = sqlite3.connect(root / "workbuddy.db")
    db.execute("create table sessions (id text, title text, custom_title text, model text,"
               " status text, created_at int, updated_at int, user_id text)")
    db.executemany("insert into sessions values (?,?,'','','',0,0,?)", [
        ("sa1", "账号A 任务一", ACCT_A),
        ("sa2", "账号A 第二任务", ACCT_A),
        ("sb1", "账号B 任务", ACCT_B),
        ("su1", "未归属任务", ""),
    ])
    db.commit()
    db.close()
    _write(root, "sa1", [
        {"type": "ai-title", "content": "账号A 任务一"},
        _usage(_ts(today, 9, 0), "a1", "deepseek-v4.1-flash", 1_000_000, 400_000, 10_000, credit=10),
        _usage(_ts(today, 9, 30), "a2", "deepseek-v4.1-flash", 500_000, 100_000, 5_000, credit=5),
    ])
    sub_dir = root / "projects" / "p" / "sa1" / "subagents"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub_rows = [
        {"role": "user", "content": [{"text": '<team summary="Grid for demo">'}],
         "timestamp": _ts(today, 10, 0)},
        _usage(_ts(today, 10, 5), "as1", "deepseek-v4.1-flash", 200_000, 0, 2_000, credit=3),
    ]
    (sub_dir / "agent-grid.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in sub_rows) + "\n",
        encoding="utf-8")
    _write(root, "sa2", [
        {"type": "ai-title", "content": "账号A 第二任务"},
        _usage(_ts(today, 11, 0), "a3", "glm-5.3-flash", 100_000, 0, 1_000, credit=4),
    ])
    _write(root, "sb1", [
        {"type": "ai-title", "content": "账号B 任务"},
        _usage(_ts(yday, 21, 0), "b1", "deepseek-v4.1-flash", 800_000, 200_000, 8_000, credit=6),
    ])
    _write(root, "su1", [
        {"type": "ai-title", "content": "未归属任务"},
        _usage(_ts(today, 12, 0), "u1", "deepseek-v4.1-flash", 300_000, 0, 3_000, credit=2),
    ])
    if with_labels:
        skel = root / "storage" / "skeleton"
        skel.mkdir(parents=True, exist_ok=True)
        (skel / "account-snapshot.json").write_text(json.dumps({
            "primary": {"version": 1, "uid": ACCT_A, "nickname": NICK_A,
                        "type": "personal", "editionType": "free", "isPro": False},
        }, ensure_ascii=False), encoding="utf-8")
    return {"today": today, "yday": yday}


def _opts_account(root, account=""):
    base = vars(_opts(root))
    base["account"] = account
    return SimpleNamespace(**base)


def _make_window(qapp, root, account=""):
    win = gui_app.MainWindow(_opts_account(root, account))
    assert wait_until(qapp, lambda: win.last_snap is not None and win.last_snap.scanned_at > 0,
                      timeout=8.0), "窗口未在超时内完成首轮扫描"
    qapp.processEvents()
    return win


def _kpi_has(card, n: int) -> bool:
    return f">{n}<" in card.value.text()


def _box_texts(box) -> list[str]:
    return [box.itemText(i) for i in range(box.count())]


# ---------------------------------------------------------------- 核心：账号投影
def test_collect_attributes_sessions_to_accounts_and_projection_sums_back(tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    snap = core.collect(_ctx(root))
    by_sid = {r["sid"]: r for r in snap.rows}
    assert by_sid["sa1"]["account"] == ACCT_A and by_sid["sa2"]["account"] == ACCT_A
    assert by_sid["sb1"]["account"] == ACCT_B and by_sid["su1"]["account"] == ""
    assert snap.total["requests"] == 6          # A 4 + B 1 + 未归属 1
    assert snap.files_by_account == {ACCT_A: 2, ACCT_B: 1, "": 1}
    assert snap.sub_files_by_account.get(ACCT_A) == 1

    a = core.project_account_snapshot(snap, ACCT_A)
    b = core.project_account_snapshot(snap, ACCT_B)
    u = core.project_account_snapshot(snap, core.UNASSIGNED_ACCOUNT)
    assert a.account == ACCT_A and b.account == ACCT_B and u.account == core.UNASSIGNED_ACCOUNT
    assert {r["sid"] for r in a.rows} == {"sa1", "sa2"}
    assert {r["sid"] for r in b.rows} == {"sb1"}
    assert {r["sid"] for r in u.rows} == {"su1"}
    assert a.total["requests"] == 4 and a.total["subagents"] == 1
    assert a.total["credit"] == pytest.approx(22.0)
    assert b.total["credit"] == pytest.approx(6.0) and u.total["credit"] == pytest.approx(2.0)
    assert a.files == 2 and a.sub_files == 1 and b.files == 1 and b.sub_files == 0
    assert sorted(a.daily_total) == [_today().isoformat()]
    assert sorted(b.daily_total) == [(_today() - timedelta(days=1)).isoformat()]
    assert list(b.model_daily_total) == ["deepseek-flash"]
    assert "glm-5.3-flash" in a.model_daily_total and "deepseek-flash" in a.model_daily_total
    assert a.subagents and "sa1" in a.subagents and "sb1" not in b.subagents
    assert set(a.model_daily_by_session["deepseek-flash"]) == {"sa1"}
    assert a.day_bounds and b.day_bounds and set(a.day_bounds) == {_today().isoformat()}

    # 各账号逐字段求和应还原全量快照（日/小时/模型/边界/积分）
    for key in ("requests", "prompt", "hit", "miss", "output", "total", "cost",
                "cost_wb", "cost_api", "tokens_wb", "tokens_api", "tokens_local",
                "credit", "credit_records", "subagents", "sub_requests", "sub_tokens",
                "all_requests", "all_tokens", "peak_requests", "offpeak_requests"):
        assert a.total[key] + b.total[key] + u.total[key] == pytest.approx(snap.total[key]), key
    for day, bucket in snap.daily_total.items():
        for key in ("requests", "total", "cost_wb", "credit", "all_requests"):
            assert sum(p.daily_total[day][key] for p in (a, b, u) if day in p.daily_total) == \
                pytest.approx(bucket[key]), (day, key)
    for day, hours in snap.hourly_total_by_day.items():
        for hour, bucket in hours.items():
            assert sum(p.hourly_total_by_day.get(day, {}).get(hour, {}).get("requests", 0)
                       for p in (a, b, u)) == bucket["requests"]
    for model, days in snap.model_daily_total.items():
        for day, bucket in days.items():
            assert sum(p.model_daily_total.get(model, {}).get(day, {}).get("all_requests", 0)
                       for p in (a, b, u)) == bucket["all_requests"]
    for day, bucket in snap.day_bounds.items():
        assert sum(p.day_bounds.get(day, {}).get("requests", 0) for p in (a, b, u)) == \
            bucket["requests"]

    # 空 / "*" 返回原快照同一对象；未知账号返回空投影而不是抛错
    assert core.project_account_snapshot(snap, "") is snap
    assert core.project_account_snapshot(snap, "*") is snap
    empty = core.project_account_snapshot(snap, "not-exist")
    assert empty.rows == [] and empty.total["requests"] == 0 and empty.files == 0


def test_session_meta_without_user_id_column_falls_back_to_unassigned(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    db = sqlite3.connect(root / "workbuddy.db")
    db.execute("create table sessions (id text, title text, custom_title text,"
               " model text, status text, created_at int, updated_at int)")
    db.execute("insert into sessions values ('s1','旧库任务','','','',0,0)")
    db.commit()
    db.close()
    meta, note = core.load_session_meta(root / "workbuddy.db")
    assert note is None and meta["s1"]["account"] == "" and meta["s1"]["title"] == "旧库任务"


def test_account_arg_resolution_and_labels(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    meta, _ = core.load_session_meta(root / "workbuddy.db")
    assert core.resolve_account_arg(meta, "") == ("", None)
    assert core.resolve_account_arg(meta, "all") == ("", None)
    assert core.resolve_account_arg(meta, ACCT_A) == (ACCT_A, None)
    assert core.resolve_account_arg(meta, ACCT_A[:8]) == (ACCT_A, None)
    assert core.resolve_account_arg(meta, core.UNASSIGNED_ACCOUNT) == (core.UNASSIGNED_ACCOUNT, None)
    _, err = core.resolve_account_arg(meta, "ffffffff")
    assert err and "未找到账号" in err
    meta2 = {"x": {"account": "abc11111-0000"}, "y": {"account": "abc11111-1111"}}
    resolved, err2 = core.resolve_account_arg(meta2, "abc11111")
    assert resolved == "" and "不唯一" in err2

    labels = core.load_account_labels(root)
    assert labels[ACCT_A]["nickname"] == NICK_A and labels[ACCT_A]["edition"] == "free"
    assert ACCT_B not in labels
    assert core.load_account_labels(tmp_path / "missing") == {}

    csv_path, json_path = tmp_path / "a.csv", tmp_path / "a.json"
    monkeypatch.setattr(sys, "argv", [
        "token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause",
        "--top", "0", "--account", ACCT_A[:8], "--csv", str(csv_path), "--json", str(json_path),
    ])
    assert core.main() == 0
    out = capsys.readouterr().out
    assert f"账号过滤 : {ACCT_A}" in out and "账号B 任务" not in out and "未归属任务" not in out
    rows = list(csv.reader(csv_path.open(encoding="utf-8-sig")))
    assert rows[0][-1] == "account"
    assert {r[-1] for r in rows[1:]} == {ACCT_A}
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["account"] == ACCT_A
    assert {s["account"] for s in payload["sessions"]} == {ACCT_A}

    monkeypatch.setattr(sys, "argv", [
        "token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause",
        "--account", "zzzzzzzz",
    ])
    assert core.main() == 2
    assert "未找到账号" in capsys.readouterr().out


# ---------------------------------------------------------------- GUI：账号切换与全局同步
def test_account_dropdown_drives_all_views_and_detail_price_window(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        box = win.account_box
        assert isinstance(box, QComboBox)
        texts = _box_texts(box)
        assert texts[0] == gui_app.ACCOUNT_ALL_TEXT
        assert len(texts) == 4
        assert f"{NICK_A} · {ACCT_A[:8]}" in texts[1]
        assert gui_app.account_label(ACCT_B, win._account_labels) == f"账号 {ACCT_B[:8]}"
        assert "未归属账号" in box.itemText(3)
        tip_b = box.itemData(2, Qt.ToolTipRole)
        assert ACCT_B in tip_b and "历史账号" in tip_b
        assert win.account_filter == "" and win.last_snap.total["requests"] == 6
        assert _kpi_has(win.kpi_req, 6)

        # 选中账号 A：KPI / 主图 / 任务表 / 提示 / 导出提示同步为 A
        box.setCurrentIndex(1)
        qapp.processEvents()
        assert win.account_filter == ACCT_A
        assert {r["sid"] for r in win.rows} == {"sa1", "sa2"}
        assert {r["sid"] for r in win.view_rows} == {"sa1", "sa2"}
        assert win.last_snap.total["requests"] == 4 and _kpi_has(win.kpi_req, 4)
        assert "2 个任务" in win.table_hint.text() and NICK_A in win.table_hint.text()
        assert NICK_A in win.kpi_cost.sub.toolTip()
        assert win.chart_total.text() == gui_app.fmt_money(win.last_snap.total["cost"])
        assert NICK_A in win.chart_meta.text()
        assert NICK_A in win.status.text()

        # 打开 A 的详情 + 价格变化窗口 + 使用报告
        opened_sid = win.view_rows[0]["sid"]
        win.open_detail(win.view_rows[0])
        dlg = win.details.get(opened_sid)
        assert dlg is not None
        assert NICK_A in dlg.session_label.text()
        win.open_price_window()
        pw = win._price_window
        assert pw is not None and pw.snap.account == ACCT_A
        assert NICK_A in pw.header_sub.text()
        assert not hasattr(pw, "report_btn")
        win.generate_usage_report()
        rw = win._report_window
        assert rw is not None and NICK_A in rw.report["account_label"]

        # 切到账号 B：A 的详情自动关闭、价格窗口重投影、旧账号冻结报告关闭
        idx_b = texts.index(f"账号 {ACCT_B[:8]}")
        box.setCurrentIndex(idx_b)
        qapp.processEvents()
        assert win.account_filter == ACCT_B
        assert opened_sid not in win.details and win._report_window is None
        assert {r["sid"] for r in win.rows} == {"sb1"} and _kpi_has(win.kpi_req, 1)
        assert win.last_snap.total["credit"] == pytest.approx(6.0)
        assert pw.snap.account == ACCT_B and pw.snap.total["requests"] == 1
        assert f"账号 {ACCT_B[:8]}" in pw.header_sub.text()
        assert ACCT_B[:8] in pw.header_sub.text()
        assert f"账号 {ACCT_B[:8]}" in win.status.text()

        # 切到未归属账号：仅未归属会话
        box.setCurrentIndex(texts.index("未归属账号"))
        qapp.processEvents()
        assert win.account_filter == core.UNASSIGNED_ACCOUNT
        assert {r["sid"] for r in win.rows} == {"su1"} and _kpi_has(win.kpi_req, 1)
        assert "未归属账号" in win.kpi_cost.sub.toolTip()

        # 切回全部账号：三个账号全部恢复
        box.setCurrentIndex(0)
        qapp.processEvents()
        assert win.account_filter == "" and win.last_snap.total["requests"] == 6
        assert {r["sid"] for r in win.rows} == {"sa1", "sa2", "sb1", "su1"}
        assert pw.snap.account == "" and pw.header_sub.text() == "按日 · 平台口径"
    finally:
        win.close()
        qapp.processEvents()


def test_account_switch_keeps_model_filter_consistent_and_export_respects_account(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        assert _kpi_has(win.kpi_req, 4)
        # 模型视图 + 账号：A 的 glm 只有 sa2
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        assert win.model_filter == "glm-5.3-flash"
        assert {r["sid"] for r in win.rows} == {"sa2"}
        assert _kpi_has(win.kpi_req, 1)
        # 切到 B（没有 glm 用量）→ 模型筛选重置为全部模型，数据只剩 B 的 flash 会话
        win.set_account_filter(ACCT_B)
        qapp.processEvents()
        assert win.model_filter == "" and win.model_box.currentText() == gui_app.MODEL_FILTER_ALL
        assert {r["sid"] for r in win.rows} == {"sb1"} and _kpi_has(win.kpi_req, 1)

        # 导出遵守当前账号过滤（CSV/JSON 与界面一致）
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        csv_path, json_path = tmp_path / "a.csv", tmp_path / "a.json"
        msgs = win.export_to("csv", str(csv_path))
        assert not any(m.startswith("[错误]") for m in msgs)
        assert "已导出" in win.status.text() and NICK_A in win.status.text()
        win.export_to("json", str(json_path))
        rows = list(csv.reader(csv_path.open(encoding="utf-8-sig")))
        assert {r[0] for r in rows[1:]} == {"sa1", "sa2"} and {r[-1] for r in rows[1:]} == {ACCT_A}
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        assert payload["account"] == ACCT_A
        assert {s["sid"] for s in payload["sessions"]} == {"sa1", "sa2"}
        assert payload["total"]["requests"] == 4
    finally:
        win.close()
        qapp.processEvents()


def test_startup_account_argument_selects_account_on_first_scan(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root, account=ACCT_B[:8])
    try:
        assert win.account_filter == ACCT_B
        assert {r["sid"] for r in win.rows} == {"sb1"}
        assert win.account_box.currentText() == f"账号 {ACCT_B[:8]}"
        assert _kpi_has(win.kpi_req, 1)
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- GUI：控件统一为展开列表
def test_scope_model_and_account_controls_are_dropdown_lists(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        # 账号 / 金额口径 / 模型信息（每百积分）/ 模型视图 全部是 QComboBox 展开列表
        assert isinstance(win.account_box, QComboBox)
        assert isinstance(win.model_box, QComboBox)
        assert isinstance(win.scope_btn, gui_app.ScopeCombo)
        assert isinstance(win.scope_btn, QComboBox)
        assert isinstance(win.kpi_eff.model_btn, gui_app.ModelCombo)
        assert isinstance(win.kpi_eff.model_btn, QComboBox)
        assert not isinstance(win.scope_btn, gui_app.QPushButton)
        assert _box_texts(win.scope_btn) == [gui_app.SCOPE_LABELS[k] for k in gui_app.SCOPE_OPTIONS]
        assert win.scope_btn.currentText() == gui_app.SCOPE_LABELS["all"]

        # 模型信息下拉列表列出当前可折算模型，选中即切换（无需单击轮换）
        mbtn = win.kpi_eff.model_btn
        models = win._efficiency_models()
        assert models and _box_texts(mbtn) == [gui_app.short_model(m) for m in models]
        assert mbtn.isEnabled() and mbtn.currentText() == gui_app.short_model(models[0])
        target = models[-1]
        mbtn.setCurrentIndex(models.index(target))
        qapp.processEvents()
        assert win.eff_model == target
        assert target in mbtn.toolTip()

        # 金额口径：主界面选「仅平台」→ 详情窗口下拉与所有 KPI 同步
        win.open_detail(win.view_rows[0])
        dlg = next(iter(win.details.values()))
        assert isinstance(dlg.dscope_btn, gui_app.ScopeCombo)
        assert dlg.dscope_btn.currentText() == gui_app.SCOPE_SHORT["all"]
        win.scope_btn.setCurrentText(gui_app.SCOPE_LABELS["wb"])
        qapp.processEvents()
        assert win.cost_scope == "wb" and dlg.dscope_btn.currentText() == gui_app.SCOPE_SHORT["wb"]

        # 详情窗口选「自付 API」→ 主界面下拉同步切换
        dlg.dscope_btn.setCurrentText(gui_app.SCOPE_SHORT["api"])
        qapp.processEvents()
        assert win.cost_scope == "api" and win.scope_btn.currentText() == gui_app.SCOPE_LABELS["api"]
        assert not win.kpi_eff.model_btn.isEnabled()
        assert "不消耗积分" in win.kpi_eff.model_btn.toolTip()
    finally:
        win.close()
        qapp.processEvents()


def test_gui_account_argument_validation(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    monkeypatch.setattr(sys, "argv", [
        "gui_app.py", "--root", str(root), "--account", "zzzzzzzz", "--shot", str(tmp_path / "x.png"),
    ])
    assert gui_app.main() == 2
    assert "未找到账号" in capsys.readouterr().out
    opts, _ = gui_app.build_parser().parse_known_args(["--account", "11111111"])
    assert opts.account == "11111111"


# ---------------------------------------------------------------- R1 审查发现回归
def test_projection_is_deep_isolated_from_full_snapshot(tmp_path):
    """投影结果必须深拷贝：就地修改投影的行/桶/Counter 不得反向污染全账号快照。"""
    root = tmp_path / "wb"
    _build_accounts_root(root)
    snap = core.collect(_ctx(root))
    a = core.project_account_snapshot(snap, ACCT_A)
    today = _today().isoformat()
    row = next(r for r in a.rows if r["sid"] == "sa1")
    assert isinstance(row["models"], Counter)
    before_models = dict(next(r for r in snap.rows if r["sid"] == "sa1")["models"])
    row["models"]["deepseek-v4.1-flash"] = 999
    row["all_models"]["hack"] = 1
    row["title"] = "被改写"
    row["unpriced"]["hack"] = 1
    assert dict(next(r for r in snap.rows if r["sid"] == "sa1")["models"]) == before_models
    assert next(r for r in snap.rows if r["sid"] == "sa1")["title"] == "账号A 任务一"
    assert "hack" not in next(r for r in snap.rows if r["sid"] == "sa1")["all_models"]
    a.subagents["sa1"].append({"sid": "fake"})
    assert len(snap.subagents["sa1"]) == 1
    a.daily_by_session["sa1"][today]["requests"] = 999
    assert snap.daily_by_session["sa1"][today]["requests"] != 999
    a.model_daily_by_session["deepseek-flash"]["sa1"][today]["all_requests"] = 999
    assert snap.model_daily_by_session["deepseek-flash"]["sa1"][today]["all_requests"] != 999
    a.model_hourly_by_session_day["deepseek-flash"]["sa1"][today][9]["all_requests"] = 999
    assert snap.model_hourly_by_session_day["deepseek-flash"]["sa1"][today][9][
        "all_requests"] != 999
    a.all_daily_by_session["sa1"][today]["requests"] = 999
    assert snap.all_daily_by_session["sa1"][today]["requests"] != 999
    sub_key = next(iter(a.sub_daily["sa1"]))
    a.sub_daily["sa1"][sub_key][today]["requests"] = 999
    assert snap.sub_daily["sa1"][sub_key][today]["requests"] != 999
    sub_model = a.sub_model_daily["deepseek-flash"]["sa1"]
    model_sub_key = next(iter(sub_model))
    sub_model[model_sub_key][today]["requests"] = 999
    assert snap.sub_model_daily["deepseek-flash"]["sa1"][model_sub_key][today][
        "requests"] != 999
    a.day_bounds_by_session["sa1"][today]["requests"] = 999
    assert snap.day_bounds_by_session["sa1"][today]["requests"] != 999
    a.excluded["sa1"] = {}
    assert "sa1" not in snap.excluded


def test_account_labels_strip_html_and_control_chars(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root, with_labels=False)
    skel = root / "storage" / "skeleton"
    skel.mkdir(parents=True, exist_ok=True)
    (skel / "account-snapshot.json").write_text(json.dumps({
        "primary": {"uid": ACCT_A, "nickname": "<b>138</b><img src=x>\n",
                    "editionType": "<i>free</i>", "isPro": False},
    }, ensure_ascii=False), encoding="utf-8")
    labels = core.load_account_labels(root)
    assert labels[ACCT_A]["nickname"] == "b138/bimg src=x"
    assert labels[ACCT_A]["edition"] == "ifree/i"
    assert "<" not in labels[ACCT_A]["nickname"] and ">" not in labels[ACCT_A]["nickname"]
    # 数据库里的 user_id 若被伪造为带标签文本，同样只保留纯文本账号键
    db = sqlite3.connect(root / "workbuddy.db")
    db.execute("update sessions set user_id=? where id='sb1'", ("<u>3333</u>",))
    db.commit()
    db.close()
    meta, _ = core.load_session_meta(root / "workbuddy.db")
    assert meta["sb1"]["account"] == "u3333/u"
    # 界面提示 / 悬停 / 下拉项均不出现原始尖括号标签
    win = _make_window(qapp, root)
    try:
        for i in range(win.account_box.count()):
            assert "<" not in win.account_box.itemText(i)
            assert "<" not in (win.account_box.itemData(i, Qt.ToolTipRole) or "")
            if (win.account_box.itemData(i) or "") == ACCT_A:
                win.account_box.setCurrentIndex(i)
                break
        qapp.processEvents()
        assert win.account_filter == ACCT_A
        assert "<" not in win.table_hint.text() and "<" not in win.kpi_cost.sub.toolTip()
        assert "<" not in win.status.text() and "<" not in win.chart_meta.text()
    finally:
        win.close()
        qapp.processEvents()


def test_unassigned_only_data_exposes_unassigned_option(qapp, tmp_path):
    """旧库/无 user_id 数据也要能显式选择「未归属账号」，直接传入非法账号回退全部。"""
    root = tmp_path / "legacy"
    root.mkdir()
    _write(root, "old1", [
        {"type": "ai-title", "content": "旧库任务"},
        _usage(_ts(_today(), 9, 0), "o1", "deepseek-v4.1-flash", 100_000, 0, 1_000, credit=1),
    ])
    win = _make_window(qapp, root)
    try:
        assert _box_texts(win.account_box) == [
            gui_app.ACCOUNT_ALL_TEXT, gui_app.ACCOUNT_UNASSIGNED_TEXT]
        win.account_box.setCurrentIndex(1)
        qapp.processEvents()
        assert win.account_filter == core.UNASSIGNED_ACCOUNT
        assert win.account_box.currentText() == gui_app.ACCOUNT_UNASSIGNED_TEXT
        assert {r["sid"] for r in win.rows} == {"old1"}
        assert win.last_snap.account == core.UNASSIGNED_ACCOUNT
        assert "未归属账号" in win.kpi_cost.sub.toolTip()
        win.set_account_filter("does-not-exist")
        qapp.processEvents()
        assert win.account_filter == "" and win.account_box.currentText() == gui_app.ACCOUNT_ALL_TEXT
        win.set_account_filter(core.UNASSIGNED_ACCOUNT)
        qapp.processEvents()
        assert win.account_filter == core.UNASSIGNED_ACCOUNT
    finally:
        win.close()
        qapp.processEvents()


def test_export_async_toast_uses_account_captured_at_start(qapp, tmp_path, monkeypatch):
    """导出启动后切换账号：文件与完成提示都必须按启动时的账号，不跟随后续切换。"""
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        out = tmp_path / "a.csv"

        def fake_start(fn, on_done, label):
            win.set_account_filter(ACCT_B)       # 模拟后台导出期间用户切到 B
            qapp.processEvents()
            on_done(fn())
            return None

        monkeypatch.setattr(win, "_start_task", fake_start)
        win.export_async("csv", str(out))
        qapp.processEvents()
        rows = list(csv.reader(out.open(encoding="utf-8-sig")))
        assert {r[0] for r in rows[1:]} == {"sa1", "sa2"}
        assert {r[-1] for r in rows[1:]} == {ACCT_A}
        assert NICK_A in win.status.text()
        assert f"账号 {ACCT_B[:8]}" not in win.status.text()
    finally:
        win.close()
        qapp.processEvents()


def test_paused_reprice_respects_account_projection_and_updates_full_snapshot(qapp, tmp_path, monkeypatch):
    """暂停态更新定价后重新计价：不得把全量快照直接塞进 last_snap，也不得让旧价残留。"""
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        old_a_cost = win.last_snap.total["cost"]
        old_full_cost = win.full_snap.total["cost"]
        win.scanner.paused = True
        book = copy.deepcopy(win.ctx.price_book)
        for entry in book.values():
            if not isinstance(entry, dict):
                continue
            for k in ("hit", "miss", "out"):
                entry[k] = entry[k] * 2
            for sub in ("peak", "cache_write"):
                if isinstance(entry.get(sub), dict):
                    for kk, vv in entry[sub].items():
                        if isinstance(vv, (int, float)):
                            entry[sub][kk] = vv * 2

        def fake_start(fn, on_done, label):
            on_done(fn())
            return None

        monkeypatch.setattr(win, "_start_task", fake_start)
        win._on_pricing_done({"ok": 5, "failed": 0, "models": len(book), "book": book,
                              "vendors": [], "updated_at": time.time()})
        qapp.processEvents()
        assert win.account_filter == ACCT_A
        assert win.last_snap.account == ACCT_A
        assert win.last_snap is not win.full_snap
        assert {r["sid"] for r in win.rows} == {"sa1", "sa2"} and _kpi_has(win.kpi_req, 4)
        new_a_cost = win.last_snap.total["cost"]
        assert new_a_cost == pytest.approx(old_a_cost * 2)
        assert win.full_snap.total["cost"] == pytest.approx(old_full_cost * 2)
        assert NICK_A in win.kpi_cost.sub.toolTip()
        # 切到全部账号：新价保留，旧价不得回弹
        win.set_account_filter("")
        qapp.processEvents()
        assert win.last_snap is win.full_snap
        assert win.last_snap.total["cost"] == pytest.approx(old_full_cost * 2)
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        assert win.last_snap.total["cost"] == pytest.approx(new_a_cost)
    finally:
        win.close()
        qapp.processEvents()


def test_scan_prunes_detail_window_when_session_vanishes(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        row = next(r for r in win.view_rows if r["sid"] == "sa1")
        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details.get("sa1")
        assert dlg is not None
        assert "未归属账号" not in dlg._session_label_text(None)
        # 会话文件被清理后重新扫描：详情窗口必须随失效会话关闭，不能残留旧标题与错误账号标签
        (root / "projects" / "p" / "sa1.jsonl").unlink()
        shutil.rmtree(root / "projects" / "p" / "sa1")
        win.scanner.nudge()
        assert wait_until(qapp, lambda: "sa1" not in {r["sid"] for r in win.last_snap.rows},
                          timeout=8.0)
        qapp.processEvents()
        assert "sa1" not in win.details
    finally:
        win.close()
        qapp.processEvents()


def test_transient_read_error_keeps_detail_window(qapp, tmp_path):
    """瞬时读取失败（文件仍在但打不开）不应误关详情窗口；文件恢复后详情继续随快照刷新。"""
    root = tmp_path / "wb"
    _build_accounts_root(root)
    win = _make_window(qapp, root)
    try:
        win.set_account_filter(ACCT_A)
        qapp.processEvents()
        row = next(r for r in win.view_rows if r["sid"] == "sa1")
        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details.get("sa1")
        assert dlg is not None
        path = root / "projects" / "p" / "sa1.jsonl"
        backup = path.read_bytes()
        path.unlink()
        path.mkdir()          # 同名目录：read_file_cached 记为 error，而不是 missing
        try:
            win.scanner.nudge()
            assert wait_until(qapp, lambda: "sa1" in (win.full_snap.read_error_sids or set())
                              and "sa1" not in {r["sid"] for r in win.last_snap.rows}, timeout=8.0)
            qapp.processEvents()
            assert win.details.get("sa1") is dlg      # 读取失败不关闭详情
            assert win.last_snap.read_errors >= 1
        finally:
            path.rmdir()
            path.write_bytes(backup)
        win.scanner.nudge()
        assert wait_until(qapp, lambda: "sa1" in {r["sid"] for r in win.last_snap.rows},
                          timeout=8.0)
        qapp.processEvents()
        assert win.details.get("sa1") is dlg and dlg.snap is win.last_snap
        assert "sa1" not in (win.full_snap.read_error_sids or set())
    finally:
        win.close()
        qapp.processEvents()
