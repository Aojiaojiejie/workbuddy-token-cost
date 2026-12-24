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
        assert len(labels) == 30 and labels[0] == f"{keys30[0][5:7]}/{keys30[0][8:10]}"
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

        # 多模型对比：两条线 + 合并平均口径
        pw._chips["deepseek-flash"].click()
        qapp.processEvents()
        names = [x["name"] for x in pw.main_chart._series]
        assert names == ["flash", "GLM-5.3 Flash"]
        assert pw.main_chart._series[0]["color"] == gui_app.MODEL_PALETTE[0]
        assert pw.main_chart._series[1]["color"] == gui_app.MODEL_PALETTE[1]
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

        # 取消选择后回到全部模型汇总
        pw._chips["deepseek-flash"].click()
        pw._chips["glm-5.3-flash"].click()
        qapp.processEvents()
        assert pw.selected_models == [] and pw._chips[""].isChecked()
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
        pw._toggle_model("glm-5.3-flash")
        qapp.processEvents()
        chips_before = len(pw._chips)
        pw.selected_models = ["glm-5.3-flash", "ghost-model"]
        pw.set_snapshot(snap)
        qapp.processEvents()
        assert len(pw._chips) == chips_before == 3
        assert pw.selected_models == ["glm-5.3-flash"]
        assert [s["name"] for s in pw.main_chart._series] == ["GLM-5.3 Flash"]

        # 最多同时对比 6 个模型
        old_elig, old_sel = pw._eligible, list(pw.selected_models)
        pw._eligible = [f"m{i}" for i in range(7)]
        pw.selected_models = [f"m{i}" for i in range(6)]
        pw._toggle_model("m6")
        assert "最多同时对比 6 个模型" in pw.chip_note.text()
        assert len(pw.selected_models) == 6
        pw._eligible, pw.selected_models = old_elig, old_sel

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
        ["--shot-price", "p.png", "--shot-detail", "d.png", "--metric", "tokens"])
    assert opts.shot_price == "p.png" and opts.shot_detail == "d.png"
    assert opts.metric == "tokens"
    defaults, _ = gui_app.build_parser().parse_known_args([])
    assert defaults.shot_price == "" and defaults.range == "today"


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
    glm = core.collect(_ctx(root, model_filter="glm-5.3-flash"))
    assert glm.total["requests"] == 1 and glm.total["credit"] == pytest.approx(9.0)
    assert glm.total["models"] == {"glm-5.3-flash": 1}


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


def fmt_money(v: float) -> str:
    return gui_app.fmt_money(v)


def _assert_money(text: str, value: float, abs_tol: float = 0.006):
    """金额文本比较：容忍 0.005 边界处浮点求和顺序导致的末位差异。"""
    assert text.startswith("¥")
    assert float(text.lstrip("¥").replace(",", "")) == pytest.approx(value, abs=abs_tol)
