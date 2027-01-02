"""模型视图（全部/单模型）与价格变化窗口：核心留档、过滤器、界面联动与导出。"""
from __future__ import annotations

import csv
import json
import os
import sys
import time
from datetime import date, datetime, timedelta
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


def wait_until(app, pred, timeout: float = 10.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(pred())


def _ts(d: date, hour: int, minute: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, hour, minute,
                        tzinfo=core.CN_TZ).timestamp() * 1000)


def _usage(ts_ms: int, mid: str, model: str = "deepseek-v4.1-flash",
           prompt: int = 1_000_000, hit: int = 0, out: int = 0, credit=None,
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


def _today() -> date:
    return datetime.now(core.CN_TZ).date()


def _build_root(root) -> dict:
    """合成数据：混用模型会话（含子 agent / 未定价 / 自付 API / 本地部署）、仅 GLM、仅未定价。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "models.json").write_text(json.dumps([
        {"id": "qwen4-35b-a3b", "name": "qwen4", "vendor": "Custom",
         "url": "http://127.0.0.1:18180", "apiKey": "local-secret"},
        {"id": "deepseek-flash", "name": "DeepSeek", "vendor": "DeepSeek",
         "url": "https://api.deepseek.com", "apiKey": "sk-secret"},
    ]), encoding="utf-8")
    today = _today()
    d1, d2 = today - timedelta(days=2), today - timedelta(days=1)

    _write(root, "multi", [
        {"type": "ai-title", "content": "混用模型任务"},
        # d1：flash 走闲时（20:00）两笔 + 子 agent 一笔；GLM 一笔
        _usage(_ts(d1, 20, 0), "m1", "deepseek-v4.1-flash", 1_000_000, 0, 0, credit=30),
        _usage(_ts(d1, 20, 5), "m2", "deepseek-v4.1-flash", 500_000, 400_000, 1_000, credit=12),
        _usage(_ts(d1, 21, 0), "m3", "glm-5.3-flash", 1_000_000, 500_000, 10_000, credit=20),
        # d2：flash 子 agent 一笔（在子文件里）+ 未定价与本地部署在 d1
        _usage(_ts(d1, 22, 0), "m4", "hy4.1-flash-free", 400_000, 0, 0, credit=8),
        _usage(_ts(d1, 22, 10), "m5", "deepseek-flash", 1_000_000, 0, 0,
               request_model_id="custom-local:deepseek-flash"),          # 自付 API
        _usage(_ts(d1, 22, 20), "m6", "qwen4-35b-a3b-custom", 1_000_000, 0, 0,
               request_model_id="custom-local:qwen4-35b-a3b"),           # 本地部署
        # today：flash / GLM 各一笔（供「今天」范围使用）
        _usage(_ts(today, 9, 30), "m7", "deepseek-v4.1-flash", 1_000_000, 1_000_000, 0, credit=5),
        _usage(_ts(today, 11, 0), "m8", "glm-5.3-flash", 200_000, 0, 50_000, credit=4),
    ])
    _write(root, "glm_only", [
        {"type": "ai-title", "content": "仅 GLM 任务"},
        _usage(_ts(d2, 21, 30), "g1", "glm-5.3-flash", 1_000_000, 1_000_000, 0, credit=6),
    ])
    _write(root, "unpriced_only", [
        {"type": "ai-title", "content": "仅未定价任务"},
        _usage(_ts(d2, 20, 10), "u1", "hy4.1-flash-free", 100_000, 0, 0, credit=2),
    ])
    # multi 的子 agent（团队消息 + 一笔 flash 用量）
    sub_dir = root / "projects" / "p" / "multi" / "subagents"
    sub_dir.mkdir(parents=True, exist_ok=True)
    sub_rows = [
        {"role": "user", "content": [{"text": '<team summary="Grid for demo">'}],
         "timestamp": _ts(d2, 21, 0)},
        _usage(_ts(d2, 21, 10), "s1", "deepseek-v4.1-flash", 300_000, 0, 0, credit=7),
    ]
    (sub_dir / "agent-grid.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in sub_rows) + "\n",
        encoding="utf-8")
    return {"today": today, "d1": d1, "d2": d2}


def _opts(root, offline=True, rng="all"):
    return SimpleNamespace(root=str(root), title="", interval=3600.0, offline=offline,
                           topmost=False, detail="", range=rng, since="", until="",
                           metric="cost", shot="", shot_detail="", shot_price="")


def _ctx(root, **overrides):
    args = core.build_parser().parse_args(
        ["--root", str(root), "--once", "--offline", "--no-pause", "--top", "0"])
    for k, v in overrides.items():
        setattr(args, k, v)
    book, src, pt = core.load_price_book(use_cache=False)
    meta, note = core.load_session_meta(root / "workbuddy.db")
    return core.Context(
        args=args, root=root, price_book=book, price_source=src, price_time=pt,
        meta=meta, meta_note=note, active_ids=core.load_active_ids(root / "sessions"),
        excluded_active=set(), since=None, until=None, holidays=set(),
        endpoints=core.load_model_endpoints(root))


def _sum(buckets: dict, keys) -> dict:
    return gui_app.sum_model_buckets(buckets, keys)


# ---------------------------------------------------------------- 核心：模型留档与过滤
def test_core_model_archives_match_daily_buckets(tmp_path):
    root = tmp_path / "wb"
    _build_root(root)
    snap = core.collect(_ctx(root))

    assert set(snap.model_daily_total) == {
        "deepseek-flash", "glm-5.3-flash", "hy4.1-flash", "qwen4-35b-a3b"}
    numeric = tuple(k for k in core.new_daily() if k not in ("cost", "cost_wb", "cost_api", "credit"))
    float_keys = ("cost", "cost_wb", "cost_api", "credit")
    for day, base in snap.daily_total.items():
        got = {k: 0.0 for k in float_keys}
        got.update({k: 0 for k in numeric})
        for days in snap.model_daily_total.values():
            b = days.get(day)
            if not b:
                continue
            for k in list(float_keys) + list(numeric):
                got[k] += b.get(k, 0)
        for k in list(float_keys) + list(numeric):
            assert got[k] == pytest.approx(base.get(k, 0)), (day, k)

    # 会话维度逐日桶与小时桶：按模型求和应与全量一致
    for sid, days in snap.daily_by_session.items():
        for day, base in days.items():
            got_cost = sum((snap.model_daily_by_session.get(m, {}).get(sid, {}).get(day) or {})
                           .get("cost", 0.0) for m in snap.model_daily_total)
            got_req = sum((snap.model_daily_by_session.get(m, {}).get(sid, {}).get(day) or {})
                          .get("requests", 0) for m in snap.model_daily_total)
            assert got_cost == pytest.approx(base["cost"])
            assert got_req == base["requests"]
    for day, hours in snap.hourly_total_by_day.items():
        for hour, base in hours.items():
            got = sum(snap.model_hourly_by_day.get(m, {}).get(day, {}).get(hour, {})
                      .get("cost", 0.0) for m in snap.model_daily_total)
            assert got == pytest.approx(base["cost"])
            got_credit = sum(snap.model_hourly_by_day.get(m, {}).get(day, {}).get(hour, {})
                             .get("credit", 0.0) for m in snap.model_daily_total)
            assert got_credit == pytest.approx(base["credit"])
    assert snap.model_hourly_by_session_day["deepseek-flash"]["multi"]

    # 混用模型归入规范名：flash 含平台 3 笔 + 自付 API 1 笔 + 子 agent 1 笔
    flash = _sum(snap.model_daily_total["deepseek-flash"],
                 snap.model_daily_total["deepseek-flash"].keys())
    assert flash["requests"] == 5 and flash["all_requests"] == 5
    assert flash["cost_api"] > 0 and flash["cost_wb"] > 0
    assert flash["cost"] == pytest.approx(flash["cost_wb"] + flash["cost_api"])
    # 未定价模型：只统计不折算；计费桶为空、all_* 留存全部记录的真实用量
    hy = _sum(snap.model_daily_total["hy4.1-flash"], snap.model_daily_total["hy4.1-flash"].keys())
    assert hy["requests"] == 0 and hy["all_requests"] == 2 and hy["cost"] == 0
    assert hy["credit"] == pytest.approx(10.0)
    assert hy["all_tokens"] == 500_000 and hy["all_prompt"] == 500_000
    assert hy["all_miss"] == 500_000 and hy["all_output"] == 0
    hy_view = gui_app.model_view_bucket(
        snap.model_daily_total["hy4.1-flash"][sorted(snap.model_daily_total["hy4.1-flash"])[0]])
    assert hy_view["requests"] == hy_view["all_requests"] > 0
    assert hy_view["priced_requests"] == 0 and hy_view["cost"] == 0
    assert hy_view["total"] == hy_view["all_tokens"] > 0
    # 本地部署：成本 0，tokens_local 计入
    qwen = _sum(snap.model_daily_total["qwen4-35b-a3b"],
                snap.model_daily_total["qwen4-35b-a3b"].keys())
    assert qwen["tokens_local"] == 1_000_000 and qwen["cost"] == 0
    assert qwen["all_requests"] == 1 and qwen["requests"] == 1

    # 子 agent 单模型留档
    sub_days = snap.sub_model_daily["deepseek-flash"]["multi"]["agent-grid"]
    sub_agg = _sum(sub_days, sub_days.keys())
    sub_all = _sum(snap.sub_daily["multi"]["agent-grid"], snap.sub_daily["multi"]["agent-grid"].keys())
    assert sub_agg["all_requests"] == 1 and sub_agg["cost"] == pytest.approx(sub_all["cost"])
    sub_rows = gui_app.sub_model_stats_in_range(snap, "deepseek-flash", "multi", sorted(sub_days))
    assert len(sub_rows) == 1 and sub_rows[0]["all_requests"] == 1 and sub_rows[0]["title"] == "demo"
    assert gui_app.sub_model_stats_in_range(snap, "glm-5.3-flash", "multi", sorted(sub_days)) == []

    # 折算口径：100 积分折算金额 = cost_wb / credit * 100
    day0 = sorted(snap.daily_total)[0]
    assert core.credit_value_per_100(snap.daily_total[day0]) == pytest.approx(
        snap.daily_total[day0]["cost_wb"] / snap.daily_total[day0]["credit"] * 100)
    assert core.credit_value_per_100({"credit": 0, "cost_wb": 1.0}) is None
    assert core.credit_value_per_100({"credit": 5, "cost_wb": 0}) is None
    assert core.credit_value_per_100({"credit": float("nan"), "cost_wb": 1.0}) is None
    assert core.credit_value_per_100({"credit": 5, "cost_wb": float("inf")}) is None
    assert core.credit_value_per_100({}) is None

    # 模型过滤：逐字段等于该模型在全量中的子集；别名归一到同一模型
    glm_snap = core.collect(_ctx(root, model_filter="glm-5.3-flash"))
    glm_all = _sum(snap.model_daily_total["glm-5.3-flash"], snap.model_daily_total["glm-5.3-flash"].keys())
    assert glm_snap.total["cost"] == pytest.approx(glm_all["cost"])
    assert glm_snap.total["requests"] == glm_all["requests"] == glm_snap.total["all_requests"]
    assert glm_snap.total["subagents"] == 0
    assert set(glm_snap.model_daily_total) == {"glm-5.3-flash"}
    assert {r["title"] for r in glm_snap.rows} == {"混用模型任务", "仅 GLM 任务"}
    flash_a = core.collect(_ctx(root, model_filter="deepseek-v4.1-flash"))
    flash_b = core.collect(_ctx(root, model_filter="deepseek-flash"))
    assert flash_a.total["cost"] == pytest.approx(flash_b.total["cost"])
    assert flash_a.total["subagents"] == 1
    assert "仅 GLM 任务" not in {r["title"] for r in flash_a.rows}

    # 过滤 + 导出：CSV 只含该模型的会话；JSON 标注 model_filter；报表带模型视图行
    out_csv, out_json = tmp_path / "o.csv", tmp_path / "o.json"
    ectx = _ctx(root, model_filter="deepseek-v4.1-flash", csv=str(out_csv), json=str(out_json))
    esnap = core.collect(ectx)
    core.export_files(ectx, esnap, quiet=True)
    rows = list(csv.reader(out_csv.open(encoding="utf-8-sig")))
    assert len(rows) == 2 and rows[1][1] in {"混用模型任务", "仅 GLM 任务"}
    assert {r[1] for r in rows[1:]} == {"混用模型任务"}
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["model_filter"] == "deepseek-flash"
    assert payload["total"]["cost"] == pytest.approx(flash_b.total["cost"])
    report = core.build_report(ectx, esnap)
    assert "模型视图 : deepseek-flash" in report


# ---------------------------------------------------------------- 界面：模型视图
def test_main_window_model_view_filters_kpi_chart_table_and_spark(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.range_key = "all"
        win.on_range_changed("all")
        qapp.processEvents()
        snap = win.last_snap
        items = [win.model_box.itemText(i) for i in range(win.model_box.count())]
        assert items[0] == "全部模型"
        assert set(items[1:]) == {"deepseek-flash", "glm-5.3-flash", "hy4.1-flash", "qwen4-35b-a3b"}
        _assert_money(win.chart_total.text(), snap.total["cost"])
        assert "模型" not in win.chart_meta.text()

        # 切到 glm-5.3-flash：KPI / 图表 / 表格 / 迷你柱全部联动
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        assert win.model_filter == "glm-5.3-flash"
        glm_days = snap.model_daily_total["glm-5.3-flash"]
        glm = _sum(glm_days, glm_days.keys())
        assert win.chart_total.text() == gui_app.fmt_money(glm["cost"])
        assert f"平台 {glm['cost_wb']:.2f}" in win.kpi_cost.sub.toolTip()
        assert "模型 glm-5.3-flash" in win.chart_meta.text()
        assert {r["title"] for r in win.rows} == {"混用模型任务", "仅 GLM 任务"}
        # 图表各日之和等于该模型区间费用
        assert sum(p["value"] for p in win.chart._points) == pytest.approx(glm["cost"])
        # 表格：费用列与模型列均按该模型显示
        idx = next(i for i in range(win.table.rowCount())
                   if win.table.item(i, 1).text() == "仅 GLM 任务")
        exp_only = _sum(snap.model_daily_by_session["glm-5.3-flash"]["glm_only"],
                        snap.model_daily_by_session["glm-5.3-flash"]["glm_only"].keys())
        assert win.table.item(idx, 2).text() == "GLM-5.3 Flash"
        assert win.table.item(idx, 5).text() == str(exp_only["requests"])
        assert win.table.item(idx, 11).text() == f"{exp_only['cost']:.4f}"
        assert win.table.item(idx, 10).text() == f"{exp_only['credit']:,.1f}"
        # 每 100 积分：平台金额 / 积分 × 100
        assert win.kpi_eff.money.text() == gui_app.fmt_money(glm["cost_wb"] / glm["credit"] * 100)
        assert win.kpi_eff.tok.text() == gui_app.fmt_tokens(glm["tokens_wb"] / glm["credit"] * 100)
        # 迷你柱取单模型会话日桶
        spark = win._spark_days()
        today_glm = snap.model_daily_by_session["glm-5.3-flash"]["multi"][snap.today]["cost"]
        assert spark["multi"][-1][0] == snap.today
        assert spark["multi"][-1][1] == pytest.approx(today_glm)
        # 子 agent 计数按模型归属：glm 无子 agent
        row_multi = next(r for r in win.rows if r["title"] == "混用模型任务")
        assert row_multi["sub_in_range"] == 0

        # 切到 deepseek-flash：含子 agent + 自付 API（cost_api 单列）
        win.model_box.setCurrentText("deepseek-flash")
        qapp.processEvents()
        row_multi = next(r for r in win.rows if r["title"] == "混用模型任务")
        assert row_multi["sub_in_range"] == 1
        flash = _sum(snap.model_daily_total["deepseek-flash"],
                     snap.model_daily_total["deepseek-flash"].keys())
        # 仅平台口径下：平台金额 = cost_wb；自付 API 不混入平台
        assert win.chart_total.text() == gui_app.fmt_money(flash["cost"])
        assert f"自付 {flash['cost_api']:.2f}" in win.kpi_cost.sub.toolTip()
        assert row_multi["cost_api"] == pytest.approx(
            _sum(snap.model_daily_by_session["deepseek-flash"]["multi"],
                 snap.model_daily_by_session["deepseek-flash"]["multi"].keys())["cost_api"])
        assert "1" == next(win.table.item(i, 3).text() for i in range(win.table.rowCount())
                           if win.table.item(i, 1).text() == "混用模型任务")

        # 未定价模型：用量（请求 / Tokens / 命中率 / 积分）照常显示，费用列显示「未定价」、不折算
        win.model_box.setCurrentText("hy4.1-flash")
        qapp.processEvents()
        assert len(win.rows) == 2
        assert all(r["requests"] == r["all_requests"] > 0 and r["priced_requests"] == 0
                   for r in win.rows)
        assert win.table.item(0, 11).text() == "未定价"
        assert "未定价" in win.kpi_cost.sub.toolTip()
        assert "未定价" in win.chart._empty
        assert win.chart_total.text() == gui_app.fmt_money(0.0)
        assert win.kpi_eff.money.text() == "—"          # 未定价没有平台折算金额
        assert win.kpi_eff.tok.text() != "—"            # 每 100 积分换到的 tokens 仍可计算
        multi_row = next(r for r in win.rows if r["title"] == "混用模型任务")
        assert multi_row["total"] == 400_000 and multi_row["requests"] == 1
        idx_hy = next(i for i in range(win.table.rowCount())
                      if win.table.item(i, 1).text() == "混用模型任务")
        assert win.table.item(idx_hy, 9).text() == "400.0K"
        # 未定价模型详情：用量为真实值、费用 ¥0 且图表说明未定价
        win.open_detail(multi_row)
        qapp.processEvents()
        dlg_hy = win.details[multi_row["sid"]]
        assert dlg_hy.main_total.text() == gui_app.fmt_money(0.0)
        assert gui_app.fmt_tokens(400_000) in dlg_hy.k_tokens.value.text()
        assert "1" in dlg_hy.k_req.value.text()
        assert "未定价" in dlg_hy.main_chart._empty
        dlg_hy.close()
        qapp.processEvents()

        # 本地部署模型：成本 0，tokens_local 保留
        win.model_box.setCurrentText("qwen4-35b-a3b")
        qapp.processEvents()
        assert len(win.rows) == 1 and win.rows[0]["tokens_local"] == 1_000_000
        assert win.rows[0]["cost"] == 0 and win.chart_total.text() == gui_app.fmt_money(0.0)

        # 切回全部模型并切换区间：过滤器保持、数值回到全量
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        qapp.processEvents()
        assert win.model_filter == ""
        assert {r["title"] for r in win.rows} == {"混用模型任务", "仅 GLM 任务", "仅未定价任务"}
        _assert_money(win.chart_total.text(), snap.total["cost"])
        win.model_box.setCurrentText("glm-5.3-flash")
        win.on_range_changed("today")
        qapp.processEvents()
        assert win.model_filter == "glm-5.3-flash" and win.range_key == "today"
        # 仅 GLM 任务只有 d2 的数据；今天只有「混用模型任务」有 GLM 用量
        assert {r["title"] for r in win.rows} == {"混用模型任务"}
        today_glm_rows = _sum(glm_days, [snap.today])
        assert win.chart_total.text() == gui_app.fmt_money(today_glm_rows["cost"])
    finally:
        win.close()
        qapp.processEvents()


def test_detail_window_follows_model_filter(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.model_box.setCurrentText("deepseek-flash")
        qapp.processEvents()
        snap = win.last_snap
        row = next(r for r in win.view_rows if r["title"] == "混用模型任务")
        win.open_detail(row)
        qapp.processEvents()
        dlg = win.details[row["sid"]]
        flash_sid = snap.model_daily_by_session["deepseek-flash"][row["sid"]]
        exp_flash = _sum(flash_sid, flash_sid.keys())
        assert dlg.main_total.text() == gui_app.fmt_money(exp_flash["cost"])
        assert "模型" not in dlg.range_meta.text()  # 范围提示保持简短
        assert dlg.range_meta.text().startswith("· 按天")
        assert not dlg.mode_seg.isHidden()
        assert dlg.mode_seg._buttons[1].text() == "子 agent 1"
        # 子 agent 明细按该模型留档聚合
        dlg._on_mode("agents")
        qapp.processEvents()
        assert dlg.tbl.rowCount() == 1
        assert dlg.tbl.item(0, 0).text() == "demo"
        assert "已计入合计" in dlg.sub_note.text()
        dlg._on_mode("daily")

        # 主看板切换模型：已打开的详情窗口同步改口径
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        glm_sid = snap.model_daily_by_session["glm-5.3-flash"][row["sid"]]
        exp_glm = _sum(glm_sid, glm_sid.keys())
        assert dlg.main_total.text() == gui_app.fmt_money(exp_glm["cost"])
        assert exp_glm["cost"] < exp_flash["cost"]
        assert dlg.sub_note.text() == "" and dlg.mode_seg.isHidden()
        assert dlg.tbl.rowCount() >= 1
        # 图表点值和 = 该会话该模型费用
        assert sum(p["value"] for p in dlg.main_chart._points) == pytest.approx(exp_glm["cost"])

        # 单日 + 模型视图：按小时桶读取该模型
        dlg._on_range("today")
        qapp.processEvents()
        today_slot = snap.model_hourly_by_session_day["glm-5.3-flash"][row["sid"]][snap.today]
        exp_today = _sum(today_slot, list(range(24)))
        assert dlg.main_total.text() == gui_app.fmt_money(exp_today["cost"])
        dlg.close()
    finally:
        win.close()
        qapp.processEvents()


def test_gui_export_respects_model_filter(qapp, tmp_path):
    root = tmp_path / "wb"
    _build_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        csv_path, json_path = tmp_path / "glm.csv", tmp_path / "glm.json"
        msgs = win.export_to("csv", str(csv_path))
        assert any("CSV ->" in m for m in msgs)
        rows = list(csv.reader(csv_path.open(encoding="utf-8-sig")))
        assert {r[1] for r in rows[1:]} == {"混用模型任务", "仅 GLM 任务"}
        win.export_to("json", str(json_path))
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        assert payload["model_filter"] == "glm-5.3-flash"
        assert {s["title"] for s in payload["sessions"]} == {"混用模型任务", "仅 GLM 任务"}
        glm_all = _sum(win.last_snap.model_daily_total["glm-5.3-flash"],
                       win.last_snap.model_daily_total["glm-5.3-flash"].keys())
        assert payload["total"]["cost"] == pytest.approx(glm_all["cost"])
        # 回到全部模型：导出不再带过滤
        win.model_box.setCurrentText(gui_app.MODEL_FILTER_ALL)
        qapp.processEvents()
        json_all = tmp_path / "all.json"
        win.export_to("json", str(json_all))
        payload_all = json.loads(json_all.read_text(encoding="utf-8"))
        assert payload_all["model_filter"] is None
        assert len(payload_all["sessions"]) == 3
    finally:
        win.close()
        qapp.processEvents()


# ---------------------------------------------------------------- 界面：价格变化窗口
def _credit_ratio(bucket) -> float | None:
    if not bucket:
        return None
    return core.credit_value_per_100(bucket)


def test_price_window_aggregate_compare_and_custom_ranges(qapp, tmp_path):
    root = tmp_path / "wb"
    info = _build_root(root)
    today, d1, d2 = info["today"], info["d1"], info["d2"]
    win = gui_app.MainWindow(_opts(root))
    try:
        win.resize(1280, 900)
        assert wait_until(qapp, lambda: win.last_snap is not None)
        snap = win.last_snap
        assert win._price_window is None
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None and pw.snap is snap
        assert pw.range_key == "30d"

        # 初始：全部模型汇总；可对比模型按积分降序；无积分/未定价模型被排除并提示
        assert pw._eligible == ["deepseek-flash", "glm-5.3-flash"]
        assert [m for m in pw.selected_models] == []
        assert pw._chips[""].isChecked() and not pw._chips["deepseek-flash"].isChecked()
        assert "不参与对比" in pw.chip_note.text()
        assert "Hy4.1 Flash（未定价）" in pw.chip_note.text()
        keys30 = gui_app.day_span(today - timedelta(days=29), today)
        assert pw._keys(snap) == keys30
        labels = pw.main_chart._labels
        multi_year = len({k[:4] for k in keys30}) > 1
        exp0 = (f"{keys30[0][2:4]}/{keys30[0][5:7]}/{keys30[0][8:10]}"
                if multi_year else f"{keys30[0][5:7]}/{keys30[0][8:10]}")
        assert len(labels) == 30 and labels[0] == exp0
        agg_series = pw.main_chart._series
        assert len(agg_series) == 1 and agg_series[0]["name"] == "全部模型"
        for got, k in zip(agg_series[0]["values"], keys30):
            want = _credit_ratio(snap.daily_total.get(k))
            if want is None:
                assert got is None
            else:
                assert got == pytest.approx(want)
        cost_wb = sum(float((snap.daily_total.get(k) or {}).get("cost_wb") or 0) for k in keys30)
        credit = sum(float((snap.daily_total.get(k) or {}).get("credit") or 0) for k in keys30)
        exp_avg = cost_wb / credit * 100
        assert pw.hero_value.text() == f"¥{exp_avg:,.2f}"
        assert f"¥{exp_avg:,.2f}" in pw.k_avg.value.text()
        assert pw.k_sum.value.text().find(fmt_money(cost_wb)) >= 0
        # 最高 / 最低单日来自合并日序列
        valid = [(v, k) for k in keys30
                 if (v := _credit_ratio(snap.daily_total.get(k))) is not None]
        hi_v, hi_d = max(valid)
        lo_v, lo_d = min(valid)
        assert hi_d in pw.k_high.sub.toolTip() and f"¥{hi_v:,.2f}" in pw.k_high.value.text()
        assert lo_d in pw.k_low.sub.toolTip() and f"¥{lo_v:,.2f}" in pw.k_low.value.text()
        # 迷你图与模型对比
        assert pw.credit_val.text() == f"{credit:,.1f}"
        assert pw.cost_val.text() == fmt_money(cost_wb)
        rank = pw.rank._rows
        assert {r["name"] for r in rank} == {"flash", "GLM-5.3 Flash"}
        assert [r["value"] for r in rank] == sorted((r["value"] for r in rank), reverse=True)

        # 选单个模型：主线切换为该模型；无数据日为 None 断点（不补零）
        pw._chips["glm-5.3-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == ["glm-5.3-flash"]
        assert not pw._chips[""].isChecked()
        s = pw.main_chart._series[0]
        assert s["name"] == "GLM-5.3 Flash"
        glm_days = snap.model_daily_total["glm-5.3-flash"]
        for got, k in zip(s["values"], keys30):
            want = _credit_ratio(glm_days.get(k))
            if want is None:
                assert got is None
            else:
                assert got == pytest.approx(want)
        glm_cw = sum(float((glm_days.get(k) or {}).get("cost_wb") or 0) for k in keys30)
        glm_cr = sum(float((glm_days.get(k) or {}).get("credit") or 0) for k in keys30)
        assert pw.hero_value.text() == f"¥{glm_cw / glm_cr * 100:,.2f}"
        rank = pw.rank._rows
        glm_row = next(r for r in rank if r["name"] == "GLM-5.3 Flash")
        assert glm_row["selected"] is True and glm_row["value"] == pytest.approx(glm_cw / glm_cr * 100)
        flash_row = next(r for r in rank if r["name"] == "flash")
        assert flash_row["selected"] is False

        # 单选模式：直接点另一个模型 → 切换为该模型（替换曲线，不叠加）
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == ["deepseek-flash"]
        assert pw._chips["deepseek-flash"].isChecked()
        assert not pw._chips["glm-5.3-flash"].isChecked()
        assert [x["name"] for x in pw.main_chart._series] == ["flash"]
        assert not pw.compare_btn.isChecked() and not pw.compare_mode
        # 回到 glm 单选，点亮「比较」后再点其他模型 → 叠加对比
        pw._chips["glm-5.3-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == ["glm-5.3-flash"]
        pw.compare_btn.click()
        qapp.processEvents()
        assert pw.compare_mode and pw.compare_btn.isChecked()
        assert "比较模式" in pw.chip_note.text()
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        assert set(pw.selected_models) == {"deepseek-flash", "glm-5.3-flash"}
        names = [x["name"] for x in pw.main_chart._series]
        assert names == ["flash", "GLM-5.3 Flash"]
        idx_flash = pw._eligible.index("deepseek-flash")
        idx_glm = pw._eligible.index("glm-5.3-flash")
        assert pw.main_chart._series[0]["color"] == gui_app.MODEL_PALETTE[idx_flash % len(gui_app.MODEL_PALETTE)]
        assert pw.main_chart._series[1]["color"] == gui_app.MODEL_PALETTE[idx_glm % len(gui_app.MODEL_PALETTE)]
        flash_days = snap.model_daily_total["deepseek-flash"]
        flash_cw = sum(float((flash_days.get(k) or {}).get("cost_wb") or 0) for k in keys30)
        flash_cr = sum(float((flash_days.get(k) or {}).get("credit") or 0) for k in keys30)
        assert pw.hero_value.text() == f"¥{(glm_cw + flash_cw) / (glm_cr + flash_cr) * 100:,.2f}"
        for got, k in zip(pw.main_chart._series[0]["values"], keys30):
            want = _credit_ratio(flash_days.get(k))
            if want is None:
                assert got is None
            else:
                assert got == pytest.approx(want)

        # 比较模式里逐个取消选择：最后一个取消后回到全部模型，并自动退出比较模式
        pw._chips["deepseek-flash"].click()
        pw._chips["glm-5.3-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == [] and pw._chips[""].isChecked()
        assert not pw.compare_mode and not pw.compare_btn.isChecked()
        assert [s["name"] for s in pw.main_chart._series] == ["全部模型"]

        # 自定义日期范围（d1..d2，不含今天）
        pw.apply_custom_range(d1, d2)
        qapp.processEvents()
        assert pw.range_key == "custom" and pw.custom_start == d1 and pw.custom_end == d2
        assert pw.range_btn.property("custom") is True
        assert pw._keys(snap) == [d1.isoformat(), d2.isoformat()]
        assert len(pw.main_chart._labels) == 2
        cw2 = sum(float((snap.daily_total.get(k) or {}).get("cost_wb") or 0) for k in (d1.isoformat(), d2.isoformat()))
        cr2 = sum(float((snap.daily_total.get(k) or {}).get("credit") or 0) for k in (d1.isoformat(), d2.isoformat()))
        assert pw.hero_value.text() == f"¥{cw2 / cr2 * 100:,.2f}"
        for got, k in zip(pw.main_chart._series[0]["values"], (d1.isoformat(), d2.isoformat())):
            want = _credit_ratio(snap.daily_total.get(k))
            if want is None:
                assert got is None
            else:
                assert got == pytest.approx(want)

        # 含无数据日：无积分记录的点留空（None），不补零、不连线
        pw.apply_custom_range(today - timedelta(days=4), d1)
        qapp.processEvents()
        gap_vals = pw.main_chart._series[0]["values"]
        assert gap_vals[:2] == [None, None]
        assert len(gap_vals) == 3
        assert gap_vals[2] == pytest.approx(_credit_ratio(snap.daily_total.get(d1.isoformat())))
        assert pw.hero_value.text() == f"¥{_credit_ratio(snap.daily_total.get(d1.isoformat())):,.2f}"

        # 自定义单日：单点仍可读（不崩、值正确）
        pw.apply_custom_range(d1, d1)
        qapp.processEvents()
        assert pw.main_chart._labels == [f"{d1.isoformat()[5:7]}/{d1.isoformat()[8:10]}"]
        only = pw.main_chart._series[0]["values"]
        assert len(only) == 1 and only[0] == pytest.approx(
            _credit_ratio(snap.daily_total.get(d1.isoformat())))
        pw.main_chart._hover = 0
        pw.repaint()
        qapp.processEvents()
        assert not pw.grab().isNull()
        assert not pw.main_chart.grab().isNull()

        # 预设区间：按天 7 天；之后切回全部
        pw._on_range("7d")
        qapp.processEvents()
        assert pw.range_key == "7d" and len(pw._keys(snap)) == 7
        pw._on_range("all")
        qapp.processEvents()
        assert pw._keys(snap)[-1] == today.isoformat()
        pw._on_range("today")
        qapp.processEvents()
        assert pw._keys(snap) == [today.isoformat()]

        # 空区间：不崩溃、显示占位
        pw.apply_custom_range(date(2001, 1, 1), date(2001, 1, 2))
        qapp.processEvents()
        assert pw.hero_value.text() == "—"
        assert all(v is None for v in pw.main_chart._series[0]["values"])
        assert pw.main_chart._values() == []
        assert pw.rank._rows == []
        assert not pw.grab().isNull()

        # 快照实时推送：筹码不重复、不丢选择，消失的模型被剔除
        pw.apply_custom_range(d1, d2)
        pw._select_model("glm-5.3-flash")
        qapp.processEvents()
        chips_before = len(pw._chips)
        pw.selected_models = ["glm-5.3-flash", "ghost-model"]
        pw.set_snapshot(snap)
        qapp.processEvents()
        assert len(pw._chips) == chips_before == 3
        assert pw.selected_models == ["glm-5.3-flash"]
        assert [s["name"] for s in pw.main_chart._series] == ["GLM-5.3 Flash"]

        # 最多同时对比 6 个模型（比较模式下第 7 个被拒绝并提示）
        old_elig, old_sel = pw._eligible, list(pw.selected_models)
        pw.compare_mode = True
        pw.compare_btn.setChecked(True)
        pw._eligible = [f"m{i}" for i in range(7)]
        pw.selected_models = [f"m{i}" for i in range(6)]
        pw._select_model("m6")
        assert "最多同时对比 6 个模型" in pw.chip_note.text()
        assert len(pw.selected_models) == 6
        pw._eligible, pw.selected_models = old_elig, old_sel
        pw.compare_mode = False
        pw.compare_btn.setChecked(False)
        pw._update_chip_note()

        # 无快照时给出提示，不创建窗口
        win._price_window = None
        pw.close()
        qapp.processEvents()
        win.last_snap = None
        win.open_price_window()
        assert win._price_window is None and "请稍后" in win.status.text()
        win.last_snap = snap

        # 重新打开并随主窗口关闭
        win.open_price_window()
        qapp.processEvents()
        assert win._price_window is not None
        win.close()
        qapp.processEvents()
        assert win._price_window is None
    finally:
        if win._price_window is not None:
            win._price_window.close()
        win.close()
        qapp.processEvents()


def test_price_window_ships_with_closed_lifecycle(qapp, tmp_path):
    """关闭价格窗口后主窗口释放引用，可再次打开；隐藏关闭清理弹层。"""
    root = tmp_path / "wb"
    _build_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        # 同一实例复用
        win.open_price_window()
        assert win._price_window is pw
        # 打开日期弹层后关闭窗口：弹层一起关闭
        pw.open_range_popup()
        qapp.processEvents()
        assert pw._range_popup is not None
        popup = pw._range_popup
        pw.close()
        assert not popup.isVisible()
        qapp.processEvents()
        assert win._price_window is None
        # 可再次打开
        win.open_price_window()
        qapp.processEvents()
        assert win._price_window is not None and win._price_window is not pw
        # Esc 走 reject() 也必须清理引用（不能只隐藏窗口留下悬挂实例）
        win._price_window.reject()
        qapp.processEvents()
        assert win._price_window is None
    finally:
        win.close()
        qapp.processEvents()


def test_gui_parser_options():
    """--shot-price / --shot-detail 参数可被解析（截图冒烟入口）。"""
    opts, _ = gui_app.build_parser().parse_known_args(
        ["--shot-price", "p.png", "--shot-detail", "d.png", "--shot-report", "r.png",
         "--metric", "tokens"])
    assert opts.shot_price == "p.png" and opts.shot_detail == "d.png"
    assert opts.shot_report == "r.png"
    assert opts.metric == "tokens"
    defaults, _ = gui_app.build_parser().parse_known_args([])
    assert defaults.shot_price == "" and defaults.shot_report == "" and defaults.range == "today"


def test_chart_isolated_points_single_day_and_hover_mapping(qapp):
    """长区间孤立有效日必须绘出；单日多序列标值错行；>48 点悬停索引不越位。"""
    from PySide6.QtCore import QPointF

    class _Ev:
        def __init__(self, x):
            self._x = x

        def position(self):
            return QPointF(self._x, 60.0)

    chart = gui_app.MultiLineChart()
    chart.resize(720, 260)
    labels = [f"01/{i % 28 + 1:02d}" for i in range(60)]
    vals = [None] * 60
    vals[5] = 12.5
    vals[30], vals[31], vals[32] = 8.0, 9.5, 7.0
    chart.set_data(labels, [f"2026-01-{i + 1:02d}" for i in range(60)],
                   [{"name": "flash", "color": gui_app.BLUE, "values": vals}], unit="¥")
    assert chart._values() == [12.5, 8.0, 9.5, 7.0]
    # 像素级验证（_hover 保持 -1，不依赖「悬停才画点」）：>48 点时孤立有效日（index 5）
    # 必须真的绘出数据色，全为 None 的日期列（index 10）同高度不得出现数据色
    img = chart.grab().toImage()
    top = gui_app.axis_scale(max(chart._values()), 3)[0]
    plot = chart._plot
    blue = gui_app.QColor(gui_app.BLUE)
    iso_x = int(round(plot.left() + chart._slot * 5.5))
    iso_y = int(round(plot.bottom() - plot.height() * 12.5 / top))
    c = img.pixelColor(iso_x, iso_y)
    assert abs(c.red() - blue.red()) < 70 and abs(c.green() - blue.green()) < 70 \
        and abs(c.blue() - blue.blue()) < 70, (c.red(), c.green(), c.blue())
    gap = img.pixelColor(int(round(plot.left() + chart._slot * 10.5)), iso_y)
    assert not (abs(gap.red() - blue.red()) < 50 and abs(gap.green() - blue.green()) < 50
                and abs(gap.blue() - blue.blue()) < 50)
    chart._hover = 31
    assert not chart.grab().isNull()
    chart.mouseMoveEvent(_Ev(chart._plot.left() + chart._slot * 31.5))
    assert chart._hover == 31
    chart.mouseMoveEvent(_Ev(chart._plot.left() + chart._slot * 59.4))
    assert chart._hover == 59
    chart.mouseMoveEvent(_Ev(chart._plot.left() + chart._slot * 5.4))
    assert chart._hover == 5
    # 单日多序列：标值错行绘制，不崩溃
    chart.set_data(["12/16"], ["2026-12-16"], [
        {"name": "flash", "color": gui_app.BLUE, "values": [3.2]},
        {"name": "GLM-5.3 Flash", "color": gui_app.GREEN, "values": [6.1]}], unit="¥")
    chart._hover = -1   # 不借悬停辅助线，单独验证两条序列的数据点都绘出
    single = chart.grab().toImage()
    top1 = gui_app.axis_scale(6.1, 3)[0]
    p1 = chart._plot
    cx = int(round(p1.center().x()))
    green = gui_app.QColor(gui_app.GREEN)
    c_low = single.pixelColor(cx, int(round(p1.bottom() - p1.height() * 3.2 / top1)))
    c_high = single.pixelColor(cx, int(round(p1.bottom() - p1.height() * 6.1 / top1)))
    assert abs(c_low.blue() - blue.blue()) < 70 and abs(c_low.red() - blue.red()) < 70
    assert abs(c_high.green() - green.green()) < 70 and abs(c_high.red() - green.red()) < 70
    # 全 None：空状态
    chart.set_data(["12/16"], ["2026-12-16"],
                   [{"name": "flash", "color": gui_app.BLUE, "values": [None]}], unit="¥")
    assert chart._values() == [] and not chart.grab().isNull()


def test_price_window_no_eligible_models(qapp, tmp_path):
    """没有任何可比模型时仍创建「全部模型」筹码、显示占位、可 Esc 关闭。"""
    root = tmp_path / "wb"
    _write(root, "u", [
        {"type": "ai-title", "content": "只有未定价"},
        _usage(_ts(_today(), 20), "u1", "hy4.1-flash-free", 100_000, 0, 0, credit=3),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        assert pw._eligible == [] and list(pw._chips) == [""]
        assert pw._chips[""].isChecked()
        assert not pw.compare_btn.isEnabled()
        assert "不参与对比" in pw.chip_note.text()
        assert pw.hero_value.text() == "—"
        assert "没有平台积分" in pw.main_chart._empty
        assert pw.rank._rows == []
        assert not pw.grab().isNull()
        pw.reject()
        qapp.processEvents()
        assert win._price_window is None
    finally:
        win.close()
        qapp.processEvents()


def test_model_options_fallback_when_selected_model_vanishes(qapp, tmp_path):
    from dataclasses import replace

    root = tmp_path / "wb"
    _build_root(root)
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.model_box.setCurrentText("glm-5.3-flash")
        qapp.processEvents()
        assert win.model_filter == "glm-5.3-flash"
        snap = win.last_snap
        fake = replace(snap, model_daily_total={
            k: v for k, v in snap.model_daily_total.items() if k != "glm-5.3-flash"})
        win._sync_model_options(fake)
        assert win.model_filter == "" and win.model_box.currentText() == "全部模型"
        items = [win.model_box.itemText(i) for i in range(win.model_box.count())]
        assert "glm-5.3-flash" not in items and items[0] == "全部模型"
    finally:
        win.close()
        qapp.processEvents()


def test_estimate_mode_filter_and_price_exclusion(qapp, tmp_path):
    """未定价按 Flash 估算：模型视图可见估算费用与标记；估算条目不得进入价格对比。"""
    root = tmp_path / "wb"
    info = _build_root(root)
    d1 = info["d1"]
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.scope.setCurrentText("未定价模型按 Flash 估算")
        win.filters_changed()

        def estimated():
            snap = win.last_snap
            if not snap:
                return False
            return bool((snap.model_daily_total.get("hy4.1-flash", {})
                         .get(d1.isoformat(), {}) or {}).get("estimated", 0))

        assert wait_until(qapp, estimated)
        win.model_box.setCurrentText("hy4.1-flash")
        qapp.processEvents()
        assert len(win.rows) == 2
        assert all(r["requests"] > 0 and r["cost"] > 0 for r in win.rows)
        assert all(r["estimated"].get("hy4.1-flash", 0) > 0 for r in win.rows)
        assert win.table.item(0, 11).text() != "未定价"
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        assert pw._eligible == ["deepseek-flash", "glm-5.3-flash"]
        assert "Hy4.1 Flash（未定价）" in pw.chip_note.text()
        assert "hy4.1-flash" not in pw._chips
        # 估算模式下使用报告如实标注「含估算」，不把估算金额冒充真实价（报告入口在主窗口）
        assert not hasattr(pw, "report_btn")
        assert win.report_btn.text() == "生成使用报告"
        win.generate_usage_report()
        qapp.processEvents()
        rw_est = win._report_window
        assert rw_est is not None and rw_est.report["estimated_requests"] > 0
        assert not rw_est.estimate_note.isHidden()
        assert "含估算" in rw_est.estimate_note.text()
        rw_est.close()
        qapp.processEvents()
        assert win._report_window is None
        pw.close()
        qapp.processEvents()
    finally:
        win.close()
        qapp.processEvents()


def test_duplicate_message_id_with_model_filter(tmp_path):
    """同一 messageId 跨模型重复：不过滤只计一次；过滤在占用 id 前，选后者仍保留。"""
    root = tmp_path / "wb"
    today = _today()
    ts = _ts(today, 20, 0)
    _write(root, "dup", [
        {"type": "ai-title", "content": "重复 ID"},
        _usage(ts, "dup1", "deepseek-v4.1-flash", 1_000_000, 0, 0, credit=3),
        _usage(ts + 1000, "dup1", "glm-5.3-flash", 1_000_000, 0, 0, credit=9),
    ])
    full = core.collect(_ctx(root))
    assert full.total["requests"] == 1
    assert full.total["models"] == {"deepseek-v4.1-flash": 1}
    assert full.day_bounds[today.isoformat()]["requests"] == 1  # 重复 id 只计一次
    glm = core.collect(_ctx(root, model_filter="glm-5.3-flash"))
    assert glm.total["requests"] == 1 and glm.total["credit"] == pytest.approx(9.0)
    assert glm.total["models"] == {"glm-5.3-flash": 1}
    assert glm.day_bounds[today.isoformat()]["requests"] == 1  # 过滤保留后出现的同 id 记录


def test_cli_model_filter_flag(tmp_path, capsys, monkeypatch):
    root = tmp_path / "wb"
    _build_root(root)
    assert core.build_parser().parse_args(
        ["--model-filter", "glm-5.3-flash"]).model_filter == "glm-5.3-flash"
    monkeypatch.setattr(sys, "argv", [
        "token_cost.py", "--root", str(root), "--once", "--offline",
        "--no-pause", "--top", "0", "--model-filter", "deepseek-v4.1-flash"])
    rc = core.main()
    out = capsys.readouterr().out
    assert rc == 0
    assert "模型视图 : deepseek-flash" in out
    assert "混用模型任务" in out and "仅 GLM 任务" not in out


def test_unpriced_model_filter_matches_gui_and_export(tmp_path):
    """--model-filter 选未定价模型：报表/CSV/JSON 用量按全部记录统计（与 GUI 模型视图一致），费用不折算。"""
    root = tmp_path / "wb"
    _build_root(root)
    snap = core.collect(_ctx(root, model_filter="hy4.1-flash"))
    assert snap.total["requests"] == 2 and snap.total["total"] == 500_000
    assert snap.total["cost"] == 0 and snap.total["cost_wb"] == 0
    assert dict(snap.total["unpriced"]) == {"hy4.1-flash-free": 2}
    # 过滤后的 day_bounds 也只统计该模型记录（与模型视图范围一致）
    assert sum(b["requests"] for b in snap.day_bounds.values()) == 2
    assert sum(b["tokens"] for b in snap.day_bounds.values()) == 500_000
    rows = {r["title"]: r for r in snap.rows}
    assert rows["混用模型任务"]["requests"] == 1 and rows["混用模型任务"]["total"] == 400_000
    assert rows["仅未定价任务"]["requests"] == 1 and rows["仅未定价任务"]["total"] == 100_000
    csv_path, json_path = tmp_path / "u.csv", tmp_path / "u.json"
    ectx = _ctx(root, model_filter="hy4.1-flash", csv=str(csv_path), json=str(json_path))
    esnap = core.collect(ectx)
    core.export_files(ectx, esnap, quiet=True)
    got = {r[1]: r for r in list(csv.reader(csv_path.open(encoding="utf-8-sig")))[1:]}
    assert got["混用模型任务"][4] == "1" and got["混用模型任务"][9] == "400000"
    assert got["混用模型任务"][13] == "0.000000"
    assert got["仅未定价任务"][4] == "1" and got["仅未定价任务"][9] == "100000"
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["model_filter"] == "hy4.1-flash"
    assert payload["total"]["requests"] == 2 and payload["total"]["total"] == 500_000
    assert payload["total"]["cost"] == 0
    # JSON 各聚合层一致：daily / hourly_by_day 与 total、sessions 同为全部记录口径且费用为 0
    assert sum(d["requests"] for d in payload["daily"].values()) == 2
    assert sum(d["total"] for d in payload["daily"].values()) == 500_000
    assert sum(d["prompt"] for d in payload["daily"].values()) == 500_000
    assert all(d["cost"] == 0 for d in payload["daily"].values())
    hourly_buckets = [b for day in payload["hourly_by_day"].values()
                      for b in day.values()]
    assert sum(b["requests"] for b in hourly_buckets) == 2
    assert sum(b["total"] for b in hourly_buckets) == 500_000
    report = core.build_report(ectx, esnap)
    assert "模型视图 : hy4.1-flash" in report and "未定价模型" in report
    assert "纳入统计 2 个会话 / 2 次请求" in report


def test_price_window_mixed_days_without_any_valid_ratio(qapp, tmp_path):
    """回归：区间总额有金额也有积分，但没有任何一天同时具备两者时不得因 max([]) 崩溃。"""
    root = tmp_path / "wb"
    today = _today()
    d1 = today - timedelta(days=1)
    _write(root, "mix", [
        {"type": "ai-title", "content": "跨日混合"},
        # d1：有平台折算金额但没有积分记录
        _usage(_ts(d1, 20, 0), "a1", "glm-5.3-flash", 1_000_000, 0, 0, credit=None),
        # 今天：有积分但只有未定价模型（折算金额为 0）
        _usage(_ts(today, 20, 0), "b1", "hy4.1-flash-free", 100_000, 0, 0, credit=5),
    ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        snap = win.last_snap
        assert snap.daily_total[d1.isoformat()]["cost_wb"] > 0
        assert snap.daily_total[d1.isoformat()]["credit"] == 0
        assert snap.daily_total[today.isoformat()]["credit"] == 5
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window
        assert pw is not None
        assert pw._eligible == []
        assert pw.hero_value.text() == "—"
        assert "—" in pw.k_high.value.text() and "—" in pw.k_low.value.text()
        assert pw.main_chart._values() == []
        assert not pw.grab().isNull()
        pw.reject()
        qapp.processEvents()
        assert win._price_window is None
    finally:
        win.close()
        qapp.processEvents()


def test_day_bounds_and_usage_report_stats(tmp_path):
    """day_bounds 留档与使用报告纯函数：各统计与快照原始数据逐一核对。"""
    from dataclasses import replace

    root = tmp_path / "wb"
    info = _build_root(root)
    today, d1, d2 = info["today"], info["d1"], info["d2"]
    snap = core.collect(_ctx(root))
    bounds = snap.day_bounds
    assert set(bounds) == {d1.isoformat(), d2.isoformat(), today.isoformat()}
    assert sum(b["requests"] for b in bounds.values()) == snap.usage_records == 11
    assert all(b["first_ts"] <= b["last_ts"] for b in bounds.values())
    all_tokens = sum(_sum(dm, dm.keys())["all_tokens"] for dm in snap.model_daily_total.values())
    assert sum(b["tokens"] for b in bounds.values()) == all_tokens

    keys = gui_app.day_span(d1, today)
    rep = gui_app.build_usage_report(snap, keys)
    tot = rep["totals"]
    assert tot["days"] == 3 and tot["active_days"] == 3
    assert tot["requests"] == sum(bounds[k]["requests"] for k in keys) == 11
    assert tot["tokens"] == sum(bounds[k]["tokens"] for k in keys) == all_tokens
    assert tot["credit"] == pytest.approx(sum(snap.daily_total[k]["credit"] for k in keys))
    assert tot["cost_wb"] == pytest.approx(sum(snap.daily_total[k]["cost_wb"] for k in keys))
    assert tot["tokens_local"] == 1_000_000
    assert tot["avg_requests"] == pytest.approx(11 / 3)

    # 模型偏好按全部记录请求数排序；四类冠军与模型表一致
    reqs = {m: _sum(dm, dm.keys())["all_requests"] for m, dm in snap.model_daily_total.items()}
    ordered = sorted(reqs.items(), key=lambda kv: (-kv[1], kv[0]))
    assert [m["model"] for m in rep["models"]] == [m for m, _ in ordered]
    assert rep["models"][0]["requests"] == max(reqs.values())
    assert rep["leaders"]["requests"] == ordered[0][0]
    assert rep["leaders"]["credit"] == "deepseek-flash"
    assert rep["leaders"]["tokens"] == ordered[0][0]

    # 单日之最与原始日桶一致
    credits = {k: snap.daily_total[k]["credit"] for k in keys}
    assert rep["peak_credit"]["day"] == max(credits, key=lambda k: credits[k])
    assert rep["peak_credit"]["value"] == pytest.approx(max(credits.values()))
    assert rep["low_credit"]["day"] == min(credits, key=lambda k: credits[k])
    toks = {k: bounds[k]["tokens"] for k in keys}
    assert rep["peak_tokens"]["day"] == max(toks, key=lambda k: toks[k])
    assert rep["peak_tokens"]["value"] == max(toks.values())
    assert rep["peak_cost"]["day"] == max(keys, key=lambda k: snap.daily_total[k]["cost_wb"])

    # 时间维度：单日跨度、最早/最晚时刻、连续使用天数
    spans = {k: (bounds[k]["last_ts"] - bounds[k]["first_ts"]) / 3_600_000 for k in keys}
    span_day = max(spans, key=lambda k: spans[k])
    assert rep["longest_span"]["day"] == span_day
    assert rep["longest_span"]["hours"] == pytest.approx(spans[span_day])
    assert rep["streak"] == {"start": d1.isoformat(), "end": today.isoformat(), "days": 3}
    earliest = min(datetime.fromtimestamp(bounds[k]["first_ts"] / 1000, core.CN_TZ).strftime("%H:%M")
                   for k in keys)
    latest = max(datetime.fromtimestamp(bounds[k]["last_ts"] / 1000, core.CN_TZ).strftime("%H:%M")
                 for k in keys)
    assert rep["earliest"]["time"] == earliest
    assert rep["latest"]["time"] == latest

    # 时段分布 24 小时按单模型小时桶的全部记录合计（含未定价/本地部署）
    h_req = [0] * 24
    for dm in snap.model_hourly_by_day.values():
        for day in keys:
            for h, b in (dm.get(day) or {}).items():
                h_req[int(h)] += b["all_requests"]
    assert sum(h_req) == tot["requests"]
    assert rep["hourly"]["requests"] == h_req
    peak_h = max(range(24), key=lambda h: (h_req[h], -h))
    assert rep["hourly"]["peak_hour_requests"] == peak_h
    assert sum(x["value"] for x in rep["top_credit_days"]) == pytest.approx(
        sum(sorted(credits.values(), reverse=True)[:3]))
    assert "最常用模型" in gui_app.report_headline(rep)

    # 空区间与缺 day_bounds 的旧快照（退回 daily_total，不崩溃）
    empty = gui_app.build_usage_report(snap, ["2001-01-01", "2001-01-02"])
    assert empty["totals"]["active_days"] == 0 and empty["leaders"]["requests"] is None
    assert "没有用量记录" in gui_app.report_headline(empty)
    legacy = gui_app.build_usage_report(replace(snap, day_bounds={}, hourly_total_by_day={}), keys)
    assert legacy["has_bounds"] is False and legacy["longest_span"] is None
    assert legacy["totals"]["active_days"] == 3
    assert legacy["totals"]["requests"] == sum(snap.daily_total[k]["requests"] for k in keys)


def test_compute_trend_fit_and_anti_overfit(qapp):
    import random

    n = 30
    linear = [None] * n
    for i in range(2, 28):
        linear[i] = 2.0 * i + 1.0
    linear[10] = linear[11] = None  # 内部缺口
    trend = gui_app.compute_trend(linear)
    assert len(trend) == n
    assert trend[:2] == [None, None] and trend[28:] == [None, None]  # 两端不外推
    assert trend[10] is not None and trend[11] is not None  # 缺口由前后数据拟合
    assert trend[15] == pytest.approx(31.0, abs=0.3)
    assert trend[5] == pytest.approx(11.0, abs=0.3)
    # 有效点不足 4 个 / 全空 → 不拟合
    assert gui_app.compute_trend([1.0, None, 2.0, None, 3.0]) == [None] * 5
    assert gui_app.compute_trend([None] * 10) == [None] * 10
    # 常数序列不抖
    assert all(v == pytest.approx(5.0) for v in gui_app.compute_trend([5.0] * 8))
    # 抗过拟合：锯齿 + 噪声的原始波动，被压成平滑趋势
    rnd = random.Random(7)
    noisy = [10.0 + (i % 2) * 8.0 - 4.0 + rnd.uniform(-1, 1) for i in range(40)]
    tr = gui_app.compute_trend(noisy)
    assert all(v is not None for v in tr)

    def rough(a):
        d2 = [a[i + 1] - 2 * a[i] + a[i - 1] for i in range(1, len(a) - 1)]
        return sum(abs(x) for x in d2) / len(d2)

    assert max(tr) - min(tr) < (max(noisy) - min(noisy)) * 0.6
    assert rough(tr) < rough(noisy) * 0.5
    # 非负输入（金额/折算值）不得拟合出负趋势：陡降末端截断为 0
    crash = gui_app.compute_trend([10.0, 9.0, 8.0, 7.0, 0.0, 0.0])
    assert all(v is None or v >= 0.0 for v in crash) and crash[-1] >= 0.0
    crash2 = gui_app.compute_trend([100.0, 100.0, 100.0, 100.0, 0.0, 0.0])
    assert all(v is None or v >= 0.0 for v in crash2)
    # 长区间性能：约 9860 天（2000→今）全有效序列必须快速返回（滑窗 + 240 锚点抽样）
    big = [float(i % 13 + 1) for i in range(9860)]
    t0 = time.perf_counter()
    bt = gui_app.compute_trend(big)
    elapsed = time.perf_counter() - t0
    assert len(bt) == 9860 and all(v is not None for v in bt)
    assert elapsed < 1.5, elapsed
    assert max(bt) - min(bt) < max(big) - min(big)  # 仍然平滑而非穿过所有点


def test_chart_trend_only_in_gap_window_still_painted(qapp):
    """缩放到纯缺口窗口（真实值全 None）时，由前后数据拟合出的趋势仍必须绘出而非空态。"""
    n = 20
    vals = [None] * n
    for i in (0, 1, 2, 17, 18, 19):
        vals[i] = 10.0 + i * 0.5
    labels = [f"03/{i + 1:02d}" for i in range(n)]
    tips = [f"2026-03-{i + 1:02d} · 测试" for i in range(n)]
    trend = gui_app.compute_trend(vals)
    assert all(trend[i] is not None for i in range(8, 14))  # 缺口内部有拟合值
    chart = gui_app.MultiLineChart()
    chart.resize(720, 260)
    chart.set_data(labels, tips,
                   [{"name": "flash", "color": gui_app.BLUE, "values": vals}], unit="¥",
                   trend=[{"name": "flash", "color": "#FF00FF", "values": trend}])
    chart._armed = True
    chart._set_zoom(8, 13)
    assert chart.visible_range() == (8, 13)
    assert all(vals[i] is None for i in range(8, 14))  # 窗口内真实值全为空
    assert any(v is not None for v in trend[8:14])     # 仅趋势有拟合值
    img = chart.grab().toImage()
    magenta = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.red() > 150 and c.blue() > 150 and c.green() < 90:
                magenta += 1
    assert magenta > 5, magenta


def test_chart_zoom_pan_reset_and_date_persistence(qapp):
    """点击激活 → 滚轮缩放（光标锚点）→ 拖动平移 → 双击复位；缩放按日期保持。"""
    from PySide6.QtCore import QPointF, Qt

    class _Btn:
        def __init__(self, x, button=Qt.LeftButton, buttons=Qt.LeftButton):
            self._x, self._b, self._bt = x, button, buttons
            self.accepted = False

        def button(self):
            return self._b

        def buttons(self):
            return self._bt

        def position(self):
            return QPointF(self._x, 80.0)

        def accept(self):
            self.accepted = True

        def ignore(self):
            self.accepted = False

    class _Wheel:
        def __init__(self, x, dy=120):
            self._x, self._dy = x, dy
            self.accepted = None

        def position(self):
            return QPointF(self._x, 80.0)

        def angleDelta(self):
            return gui_app.QPoint(0, self._dy)

        def accept(self):
            self.accepted = True

        def ignore(self):
            self.accepted = False

    n = 60
    labels = [f"01/{i % 28 + 1:02d}" for i in range(n)]
    tips = [f"2026-01-{i + 1:02d} · 测试" for i in range(n)]
    vals = [float(i % 7 + 1) for i in range(n)]
    chart = gui_app.MultiLineChart()
    chart.resize(720, 260)
    chart.set_data(labels, tips, [{"name": "flash", "color": gui_app.BLUE, "values": vals}], unit="¥")
    assert not chart.grab().isNull()
    assert chart.visible_range() == (0, n - 1)
    mid = chart._plot.left() + chart._plot.width() * 0.5
    # 未点击激活时滚轮不生效
    w = _Wheel(mid, 120)
    chart.wheelEvent(w)
    assert chart.visible_range() == (0, n - 1) and w.accepted is False
    # 点一下激活
    chart.mousePressEvent(_Btn(mid))
    chart.mouseReleaseEvent(_Btn(mid))
    assert chart._armed
    chart.wheelEvent(w)
    assert w.accepted is True
    lo, hi = chart.visible_range()
    assert hi - lo + 1 < n and lo <= 30 <= hi
    assert chart.zoom_state() == (tips[lo][:10], tips[hi][:10])
    # 连续放大到最小 6 个点
    cx = chart._plot.left() + chart._plot.width() * 0.5
    for _ in range(15):
        chart.wheelEvent(_Wheel(cx, 120))
    lo, hi = chart.visible_range()
    assert hi - lo + 1 == 6
    # 缩小到底自动复位为全量
    for _ in range(30):
        chart.wheelEvent(_Wheel(cx, -120))
    assert chart.visible_range() == (0, n - 1) and chart.zoom_state() is None
    # 靠右放大后拖动平移
    chart.zoom_at(chart._plot.left() + chart._plot.width() * 0.9, 4.0)
    chart.grab()
    lo0, hi0 = chart.visible_range()
    count = hi0 - lo0 + 1
    p0 = chart._plot.left() + 180
    chart.mousePressEvent(_Btn(p0))
    chart.mouseMoveEvent(_Btn(p0 + 220))
    lo1, hi1 = chart.visible_range()
    assert hi1 - lo1 + 1 == count and lo1 < lo0  # 向右拖 → 窗口前移
    chart.mouseReleaseEvent(_Btn(p0 + 220))
    # 双击复位
    chart.mouseDoubleClickEvent(_Btn(cx))
    assert chart.visible_range() == (0, n - 1) and chart.zoom_state() is None
    # 缩放按日期保持：同样日期的新快照刷新后不跳回全量
    chart.zoom_at(cx, 3.0)
    z = chart.zoom_state()
    assert z is not None
    chart.set_data(labels, tips, [{"name": "flash", "color": gui_app.BLUE,
                                   "values": [v * 2 for v in vals]}], unit="¥")
    assert chart.zoom_state() == z and chart.visible_range() != (0, n - 1)
    # 数据不再包含缩放的日期区间 → 自动复位
    chart.set_data(labels[:10], tips[:10],
                   [{"name": "flash", "color": gui_app.BLUE, "values": vals[:10]}], unit="¥")
    assert chart.zoom_state() is None and chart.visible_range() == (0, 9)


def test_price_window_trend_and_compare_controls(qapp, tmp_path, monkeypatch):
    root = tmp_path / "wb"
    info = _build_root(root)
    d1 = info["d1"]
    # 补充 4 个更早的活跃日，使 30 天区间有 ≥4 个有效折算日（趋势可拟合）
    for k in range(3, 7):
        day = info["today"] - timedelta(days=k)
        _write(root, f"extra{k}", [
            {"type": "ai-title", "content": f"补充任务{k}"},
            _usage(_ts(day, 20, 0), f"e{k}", "deepseek-v4.1-flash",
                   1_000_000, 500_000, 0, credit=2),
        ])
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        win.open_price_window()
        qapp.processEvents()
        pw = win._price_window

        # 趋势按钮：默认关；点亮后出现虚线趋势序列与图例
        assert pw.trend_btn.isEnabled() and not pw.trend_btn.isChecked()
        assert pw.main_chart._trend == []
        pw.trend_btn.click()
        qapp.processEvents()
        assert pw.trend_btn.isChecked()
        assert len(pw.main_chart._trend) == 1
        tr = pw.main_chart._trend[0]
        data = pw.main_chart._series[0]["values"]
        assert tr["name"] == "全部模型" and len(tr["values"]) == len(data)
        valid_idx = [i for i, v in enumerate(data) if v is not None]
        assert tr["values"][valid_idx[0]] is not None and tr["values"][valid_idx[-1]] is not None
        assert all(tr["values"][i] is None for i in range(valid_idx[0]))
        assert all(tr["values"][i] is None for i in range(valid_idx[-1] + 1, len(data)))
        legend_texts = [lbl.text() for lbl in pw.legend_host.findChildren(gui_app.QLabel)]
        assert any("趋势（拟合）" in x for x in legend_texts)
        assert not pw.grab().isNull()
        # 趋势结果按序列数值缓存：同一数据刷新快照时不重复拟合
        mono_calls = []
        real_trend = gui_app.compute_trend

        def counting_trend(v, *a, **k):
            mono_calls.append(1)
            return real_trend(v, *a, **k)

        monkeypatch.setattr(gui_app, "compute_trend", counting_trend)
        cached_vals = pw.main_chart._trend[0]["values"]
        pw.set_snapshot(pw.snap)
        qapp.processEvents()
        assert mono_calls == []
        assert pw.main_chart._trend[0]["values"] is cached_vals
        # 数据变化后缓存失效重算；缓存达到 32 条时清空重建
        from dataclasses import replace

        base = pw.snap
        day_key = d1.isoformat()

        def bumped(extra):
            dt = dict(base.daily_total)
            b = dict(dt[day_key])
            b["cost_wb"] = float(b["cost_wb"]) + extra
            dt[day_key] = b
            return replace(base, daily_total=dt)

        pw.set_snapshot(bumped(5.0))
        qapp.processEvents()
        assert len(mono_calls) >= 1
        pw._trend_cache = {("x", i): [] for i in range(32)}
        before_calls = len(mono_calls)
        pw.set_snapshot(bumped(6.0))
        qapp.processEvents()
        assert len(mono_calls) > before_calls
        assert len(pw._trend_cache) == 1
        pw.set_snapshot(base)
        qapp.processEvents()
        pw.trend_btn.click()
        qapp.processEvents()
        assert pw.main_chart._trend == []
        assert not any("趋势（拟合）" in lbl.text()
                       for lbl in pw.legend_host.findChildren(gui_app.QLabel))
        monkeypatch.setattr(gui_app, "compute_trend", real_trend)

        # 单选切换 → 比较按钮点亮 → 多选叠加 → 再次点击取消
        pw._chips["glm-5.3-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == ["glm-5.3-flash"] and not pw.compare_mode
        pw.compare_btn.click()
        qapp.processEvents()
        assert pw.compare_mode and pw.compare_btn.isChecked()
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        assert set(pw.selected_models) == {"glm-5.3-flash", "deepseek-flash"}
        assert len(pw.main_chart._series) == 2
        assert pw.compare_btn.isChecked() and pw.compare_mode
        # 再点一次已选模型取消叠加，仍在比较模式
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == ["glm-5.3-flash"] and pw.compare_mode
        assert [s["name"] for s in pw.main_chart._series] == ["GLM-5.3 Flash"]
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        assert len(pw.selected_models) == 2 and pw.compare_mode
        # 关闭比较按钮：多选折叠为最先选中的那个（单选模式）
        pw.compare_btn.click()
        qapp.processEvents()
        assert not pw.compare_mode and pw.selected_models == ["glm-5.3-flash"]
        assert [s["name"] for s in pw.main_chart._series] == ["GLM-5.3 Flash"]
        assert not pw._chips["deepseek-flash"].isChecked()
        # 比较开启时点「全部模型」→ 清空并退出比较
        pw.compare_btn.click()
        qapp.processEvents()
        assert pw.compare_mode
        pw._chips[""].click()
        qapp.processEvents()
        assert pw.selected_models == [] and not pw.compare_mode
        assert not pw.compare_btn.isChecked() and pw._chips[""].isChecked()

        # 单日区间只有 1 个有效点：趋势不可用（自动关闭并禁用按钮）
        pw.trend_btn.click()
        qapp.processEvents()
        pw.apply_custom_range(d1, d1)
        qapp.processEvents()
        assert pw.main_chart._values() != []
        assert not pw.trend_btn.isEnabled() and not pw.trend_btn.isChecked()
        assert pw.main_chart._trend == []
        pw.reject()
        assert not pw.isVisible()
        qapp.processEvents()
        assert win._price_window is None
    finally:
        win.close()
        qapp.processEvents()


def test_usage_report_window_freeze_and_lifecycle(qapp, tmp_path):
    from dataclasses import replace

    root = tmp_path / "wb"
    info = _build_root(root)
    today, d1 = info["today"], info["d1"]
    win = gui_app.MainWindow(_opts(root))
    try:
        assert wait_until(qapp, lambda: win.last_snap is not None)
        win.on_range_changed("all")
        orig_snap = win.last_snap
        win.apply_custom_range(d1, today)
        qapp.processEvents()

        win.report_btn.click()
        qapp.processEvents()
        rw = win._report_window
        assert rw is not None and rw.report["totals"]["active_days"] == 3
        frozen = json.loads(json.dumps(rw.report["totals"]))
        assert frozen["requests"] == sum(b["requests"] for b in orig_snap.day_bounds.values())
        # 报告窗口内容与美观结构
        assert "最常用模型" in rw.awards and "%" in rw.awards["最常用模型"].sub.toolTip()
        assert len(rw.kpi_cards) == 6
        assert len(rw.model_bars._rows) == len(rw.report["models"])
        assert "单日积分 Top 3" in rw.top_days_label.text()
        assert len(rw.hour_chart._points) == 24
        assert not rw.grab().isNull()

        # 生成后冻结：后续快照变化不改变已打开报告
        fake = replace(orig_snap, daily_total={
            d: {**b, "credit": b["credit"] * 2} for d, b in orig_snap.daily_total.items()})
        win.on_snapshot((fake, win._round_no + 1), keep_prev=True)
        qapp.processEvents()
        assert win._report_window is rw and rw.report["totals"] == frozen
        # 再次手动生成：重新计算并替换为新的报告窗口
        win.generate_usage_report()
        qapp.processEvents()
        rw2 = win._report_window
        assert rw2 is not None and rw2 is not rw
        assert rw2.report["totals"]["credit"] == pytest.approx(frozen["credit"] * 2)
        rw2.reject()
        qapp.processEvents()
        assert win._report_window is None
        # 关闭按钮路径（closeEvent）同样清理引用并隐藏
        win.generate_usage_report()
        qapp.processEvents()
        rw_close = win._report_window
        assert rw_close is not None
        rw_close.close()
        assert not rw_close.isVisible()
        qapp.processEvents()
        assert win._report_window is None

        # 空区间不生成，并提示
        win.on_snapshot((orig_snap, win._round_no + 1), keep_prev=True)
        win.apply_custom_range(date(2001, 1, 1), date(2001, 1, 2))
        qapp.processEvents()
        win.generate_usage_report()
        qapp.processEvents()
        assert win._report_window is None
        assert "暂无用量记录" in win.status.text()

        # 关闭主窗口时报告窗口一并关闭
        win.apply_custom_range(d1, today)
        qapp.processEvents()
        win.generate_usage_report()
        qapp.processEvents()
        rw3 = win._report_window
        assert rw3 is not None and rw3.isVisible()
        closed_flags = []
        rw3.closed.connect(lambda: closed_flags.append(1))
        win.close()
        qapp.processEvents()
        assert win._report_window is None
        assert closed_flags == [1]
        assert win._price_window is None
    finally:
        win.close()
        qapp.processEvents()


def test_usage_report_zero_credit_and_request_fallback(qapp, tmp_path):
    """0 积分活跃日不参与最低积分；积分全为 0 时不伪造积分峰值，按请求展示并如实标注。"""
    today = _today()
    d1 = today - timedelta(days=1)
    mj = [{"id": "deepseek-flash", "name": "DeepSeek", "vendor": "DeepSeek",
           "url": "https://api.deepseek.com", "apiKey": "x"}]
    root = tmp_path / "wb1"
    root.mkdir()
    (root / "models.json").write_text(json.dumps(mj), encoding="utf-8")
    _write(root, "mix", [
        {"type": "ai-title", "content": "混合积分日"},
        _usage(_ts(d1, 10, 0), "a1", "deepseek-v4.1-flash", 1_000_000, 0, 0, credit=10),
        _usage(_ts(today, 15, 0), "a2", "deepseek-flash", 1_000_000, 0, 0,
               request_model_id="custom-local:deepseek-flash"),  # 自付 API，无积分
    ])
    snap = core.collect(_ctx(root))
    rep = gui_app.build_usage_report(snap, [d1.isoformat(), today.isoformat()])
    assert rep["totals"]["active_days"] == 2
    assert rep["peak_credit"]["day"] == d1.isoformat()
    assert rep["peak_credit"]["value"] == pytest.approx(10.0)
    assert rep["hourly"]["has_credit"] is True and rep["hourly"]["peak_hour_credit"] == 10

    root2 = tmp_path / "wb2"
    root2.mkdir()
    (root2 / "models.json").write_text(json.dumps(mj), encoding="utf-8")
    _write(root2, "selfonly", [
        {"type": "ai-title", "content": "仅自付"},
        _usage(_ts(today, 15, 0), "b1", "deepseek-flash", 1_000_000, 0, 0,
               request_model_id="custom-local:deepseek-flash"),
        _usage(_ts(d1, 9, 0), "b2", "deepseek-flash", 500_000, 0, 0,
               request_model_id="custom-local:deepseek-flash"),
    ])
    snap2 = core.collect(_ctx(root2))
    rep2 = gui_app.build_usage_report(snap2, [d1.isoformat(), today.isoformat()])
    assert rep2["low_credit"] is None and rep2["peak_credit"] is None
    h = rep2["hourly"]
    assert h["has_credit"] is False and h["peak_hour_credit"] is None
    assert h["requests"][15] == 1 and h["requests"][9] == 1
    assert max(h["requests"]) == 1 and h["peak_hour_requests"] in (9, 15)
    assert all(v == 0 for v in h["credits"])
    rw = gui_app.UsageReportWindow(None, rep2)
    try:
        assert "单日最低积分（有积分日）" in rw.awards
        assert "最活跃时段（按请求）" in rw.awards
        assert "无积分记录" in rw.awards["最活跃时段（按请求）"].sub.toolTip()
        labels = [lbl.text() for lbl in rw.findChildren(gui_app.QLabel)]
        assert any("时段分布 · 按请求" in t for t in labels)
        assert len(rw.hour_chart._points) == 24
        assert sum(pt["value"] for pt in rw.hour_chart._points) == 2
        assert rw.estimate_note.isHidden()
        assert not rw.grab().isNull()
    finally:
        rw.close()
        qapp.processEvents()


def fmt_money(v: float) -> str:
    return gui_app.fmt_money(v)


def _assert_money(text: str, value: float, abs_tol: float = 0.006):
    """金额文本比较：容忍 0.005 边界处浮点求和顺序导致的末位差异。"""
    assert text.startswith("¥")
    assert float(text.lstrip("¥").replace(",", "")) == pytest.approx(value, abs=abs_tol)
