from __future__ import annotations

import copy
import json
import sqlite3
import sys
from datetime import date, datetime
from types import SimpleNamespace

import pytest

import token_cost as core

CN = core.CN_TZ


def ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=CN).timestamp() * 1000)


def usage(ts_ms: int, mid: str, model: str = "deepseek-v4.1-flash",
          prompt: int = 1000, hit: int = 800, out: int = 100,
          credit=None, request_model_id: str = "") -> dict:
    raw = {
        "prompt_tokens": prompt,
        "prompt_cache_hit_tokens": hit,
        "prompt_cache_miss_tokens": prompt - hit,
        "completion_tokens": out,
    }
    if credit is not None:
        raw["credit"] = credit
    pd = {"model": model, "messageId": mid, "rawUsage": raw}
    if request_model_id:
        pd["requestModelId"] = request_model_id
    return {"timestamp": ts_ms, "id": mid, "providerData": pd}


def write_session(root, sid: str, records: list[dict], project: str = "proj"):
    folder = root / "projects" / project
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sid}.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def make_args(**over):
    base = dict(title="", include_pro=False, all_models=False, peak="auto",
                exclude_current=False, top=0, list=False, csv="", json="",
                offline=True, price_refresh=0, watch=0.0, count=0)
    base.update(over)
    return SimpleNamespace(**base)


def make_ctx(tmp_path, args=None, **over) -> core.Context:
    root = tmp_path / ".workbuddy"
    (root / "projects").mkdir(parents=True, exist_ok=True)
    ctx = core.Context(
        args=args or make_args(), root=root,
        price_book=copy.deepcopy(core.BUILTIN_PRICE_BOOK), price_source="test", price_time=0.0,
        meta={}, meta_note=None, active_ids=set(), excluded_active=set(),
        since=None, until=None, holidays=set(),
    )
    for key, value in over.items():
        setattr(ctx, key, value)
    return ctx


# ---------------------------------------------------------------- parsing
def test_parse_record_raw_usage():
    rec = core.parse_record(usage(0, "m1"))
    assert rec == {"prompt": 1000, "hit": 800, "miss": 200, "output": 100,
                   "model": "deepseek-v4.1-flash", "message_id": "m1",
                   "credit": None, "request_model_id": "", "cache_write": 0}


def test_parse_record_cached_tokens_fallback():
    record = {
        "providerData": {
            "model": "deepseek-flash",
            "messageId": "m2",
            "rawUsage": {
                "prompt_tokens": 1000,
                "prompt_cache_hit_tokens": 0,
                "prompt_cache_miss_tokens": 0,
                "prompt_tokens_details": {"cached_tokens": 600},
                "completion_tokens": 20,
            },
        }
    }
    rec = core.parse_record(record)
    assert (rec["hit"], rec["miss"]) == (600, 400)


def test_parse_record_message_usage():
    record = {
        "message": {"usage": {"input_tokens": 500,
                              "cache_read_input_tokens": 100,
                              "output_tokens": 50}},
        "providerData": {"model": "glm-4.6", "messageId": "m3"},
    }
    rec = core.parse_record(record)
    assert rec == {"prompt": 500, "hit": 100, "miss": 400, "output": 50,
                   "model": "glm-4.6", "message_id": "m3", "credit": None,
                   "request_model_id": "", "cache_write": 0}


def test_parse_record_without_usage_returns_none():
    assert core.parse_record({"type": "ai-title", "content": "x"}) is None


# ---------------------------------------------------------------- peak logic
@pytest.mark.parametrize("moment,expected", [
    ((2026, 11, 11, 8, 59), False),
    ((2026, 11, 11, 9, 0), True),
    ((2026, 11, 11, 11, 59), True),
    ((2026, 11, 11, 12, 0), False),
    ((2026, 11, 11, 13, 59), False),
    ((2026, 11, 11, 14, 0), True),
    ((2026, 11, 11, 17, 59), True),
    ((2026, 11, 11, 18, 0), False),
    ((2026, 11, 14, 10, 0), False),   # Saturday
])
def test_is_peak_boundaries(moment, expected):
    assert core.is_peak(ts(*moment), set()) is expected


def test_is_peak_holiday_override():
    holiday = ts(2026, 11, 11, 10, 0)
    assert core.is_peak(holiday, set()) is True
    assert core.is_peak(holiday, {"2026-11-11"}) is False


# ---------------------------------------------------------------- collection
def test_collect_aggregates_and_deduplicates(tmp_path):
    ctx = make_ctx(tmp_path)
    root = ctx.root
    write_session(root, "s1", [
        {"type": "ai-title", "content": "Demo Peak"},
        usage(ts(2026, 11, 11, 10), "m1"),
        usage(ts(2026, 11, 11, 10), "m1"),              # duplicate message id
        usage(ts(2026, 11, 11, 20), "m2", prompt=2000, hit=1500, out=300),
    ])
    ctx.meta, _ = core.load_session_meta(root / "workbuddy.db")

    snap = core.collect(ctx)

    assert len(snap.rows) == 1
    row = snap.rows[0]
    assert row["title"] == "Demo Peak"
    assert row["requests"] == 2
    assert row["prompt"] == 3000
    assert row["hit"] == 2300
    assert row["miss"] == 700
    assert row["output"] == 400
    assert row["total"] == 3400
    assert row["peak_requests"] == 1
    assert row["offpeak_requests"] == 1
    assert row["cost"] == pytest.approx(0.002962, rel=1e-9)
    assert snap.total["cost"] == pytest.approx(0.002962, rel=1e-9)
    assert snap.hit_rate == pytest.approx(2300 / 3000 * 100)
    assert snap.daily_total["2026-11-11"]["requests"] == 2
    assert snap.daily_total["2026-11-11"]["cost"] == pytest.approx(0.002962, rel=1e-9)


def test_collect_uses_sessions_table_title(tmp_path):
    ctx = make_ctx(tmp_path)
    root = ctx.root
    write_session(root, "s2", [usage(ts(2026, 11, 11, 10), "m1")])
    con = sqlite3.connect(root / "workbuddy.db")
    con.execute(
        "create table sessions (id,title,custom_title,model,status,created_at,updated_at)"
    )
    con.execute("insert into sessions values (?,?,?,?,?,?,?)",
                ("s2", "raw title", "Custom Title", "deepseek-v4.1-flash", "active", "", ""))
    con.commit()
    con.close()

    ctx.meta, note = core.load_session_meta(root / "workbuddy.db")
    snap = core.collect(ctx)
    assert note is None
    assert snap.rows[0]["title"] == "Custom Title"


def test_collect_excludes_non_flash_models(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s3", [
        usage(ts(2026, 11, 11, 10), "m1", model="deepseek-v4.1-flash"),
        usage(ts(2026, 11, 11, 10), "m2", model="glm-4.6"),
    ])
    snap = core.collect(ctx)
    assert snap.total["requests"] == 1
    assert snap.excluded["s3"]["glm-4.6"]["requests"] == 1

    ctx.args.all_models = True
    snap_all = core.collect(ctx)
    assert snap_all.total["requests"] == 2


def test_excluded_active_session_is_skipped(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s4", [usage(ts(2026, 11, 11, 10), "m1")])
    ctx.excluded_active = {"s4"}
    assert core.collect(ctx).rows == []


def test_load_active_ids(tmp_path):
    sessions = tmp_path / ".workbuddy" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "a.json").write_text(
        json.dumps({"kind": "interactive", "sessionId": "s1"}), encoding="utf-8")
    (sessions / "b.json").write_text(
        json.dumps({"kind": "background", "sessionId": "s2"}), encoding="utf-8")
    (sessions / "bad.json").write_text("{not json", encoding="utf-8")
    assert core.load_active_ids(sessions) == {"s1"}


# ---------------------------------------------------------------- reporting
def test_build_report_and_export(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s5", [
        {"type": "ai-title", "content": "Export Demo"},
        usage(ts(2026, 11, 11, 10), "m1"),
    ])
    snap = core.collect(ctx)

    report = core.build_report(ctx, snap)
    assert "Export Demo" in report
    assert "合计" in report
    assert "0.0012" in report

    ctx.args.csv = str(tmp_path / "out.csv")
    ctx.args.json = str(tmp_path / "out.json")
    core.export_files(ctx, snap, quiet=True)

    csv_text = (tmp_path / "out.csv").read_text(encoding="utf-8-sig")
    assert csv_text.splitlines()[0].startswith("session_id,title,status,model")
    assert "Export Demo" in csv_text

    payload = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert payload["version"] == core.VERSION
    assert payload["sessions"][0]["sid"] == "s5"
    assert payload["daily"]["2026-11-11"]["requests"] == 1


def test_build_parser_defaults():
    args = core.build_parser().parse_args([])
    assert args.root.endswith(".workbuddy")
    assert args.peak == "auto"
    assert args.top == 20
    assert args.once is False


# ---------------------------------------------------------------- sub-agents
def write_subagent(root, sid: str, name: str, records: list[dict],
                   project: str = "proj"):
    folder = root / "projects" / project / sid / "subagents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"agent-{name}.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    return path


def teammate(name: str) -> dict:
    return {
        "type": "message", "role": "user",
        "content": [{"type": "input_text",
                     "text": f'<teammate-message teammate_id="team-lead" '
                             f'summary="Initial task assignment for {name}">go</teammate-message>'}],
    }


def test_collect_merges_subagent_usage(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    write_subagent(ctx.root, "s1", "grid", [
        teammate("grid"),
        usage(ts(2026, 11, 11, 11), "a1", prompt=2000, hit=1000, out=500),
        usage(ts(2026, 11, 11, 11), "a2", prompt=1000, hit=1000, out=100),
    ])

    snap = core.collect(ctx)

    assert snap.sub_files == 1
    assert len(snap.rows) == 1
    row = snap.rows[0]
    assert row["requests"] == 3           # 1 直连 + 2 子 agent
    assert row["subagents"] == 1
    assert row["sub_requests"] == 2
    assert row["sub_tokens"] == 3600
    assert snap.subagents["s1"][0]["title"] == "grid"
    assert snap.total["requests"] == 3
    assert snap.daily_total["2026-11-11"]["requests"] == 3


def test_subagent_duplicate_message_id_counted_once(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "shared")])
    write_subagent(ctx.root, "s1", "ink", [teammate("ink"),
                                           usage(ts(2026, 11, 11, 10), "shared")])
    snap = core.collect(ctx)
    assert snap.rows[0]["requests"] == 1
    assert snap.rows[0]["subagents"] == 0   # 子 agent 没有独立用量，不单列


def test_dynamic_pricing_annotates_only_unpriced_models(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "mix", [
        usage(ts(2026, 11, 11, 10), "m1", model="deepseek-v4.1-flash"),
        usage(ts(2026, 11, 11, 10), "m2", model="glm-5.3-flash", prompt=5000,
              hit=0, out=500),
        usage(ts(2026, 11, 11, 10), "m3", model="unknown-model-x"),
    ])
    write_session(ctx.root, "only_hy", [
        usage(ts(2026, 11, 11, 10), "g1", model="hy4-free", prompt=4000, hit=0, out=400),
    ])

    snap = core.collect(ctx)

    mix = next(r for r in snap.rows if r["sid"] == "mix")
    # Flash 与 GLM 均按各自官方价计费；未知模型只标注
    assert mix["requests"] == 2
    assert mix["all_requests"] == 3
    assert dict(mix["all_models"]) == {"deepseek-v4.1-flash": 1, "glm-5.3-flash": 1,
                                       "unknown-model-x": 1}
    assert core.other_models(mix) == ["unknown-model-x"]
    assert "glm-5.3-flash" not in mix["unpriced"]
    assert snap.excluded["mix"]["unknown-model-x"]["requests"] == 1
    # hy4-free 映射到官方 hy4-flash 价（0.02 / 0.5 / 2.0），10:00 无峰谷区分
    hy = next(r for r in snap.rows if r["sid"] == "only_hy")
    assert hy["requests"] == 1 and hy["cost"] == pytest.approx(0.0028)
    assert hy["cost_wb"] == pytest.approx(0.0028)
    assert core.other_models(hy) == []
    assert snap.total["requests"] == 3
    assert snap.total["credit"] == 0
    assert snap.total["no_credit_records"] == 4


def test_all_model_daily_buckets_for_range_annotation(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10), "m1", model="deepseek-v4.1-flash"),
        usage(ts(2026, 11, 12, 10), "m2", model="hy3"),
    ])
    snap = core.collect(ctx)
    day = snap.all_daily_by_session["s1"]
    assert day["2026-11-12"]["models"]["hy3"] == [1, 1100]
    assert day["2026-11-11"]["models"]["deepseek-v4.1-flash"][0] == 1


def test_file_cache_invalidates_on_change(tmp_path):
    ctx = make_ctx(tmp_path)
    path = write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    assert core.collect(ctx).total["requests"] == 1
    assert core.collect(ctx).total["requests"] == 1     # 命中缓存，结果一致

    path.write_text(json.dumps(usage(ts(2026, 11, 11, 11), "m2")) + "\n"
                    + json.dumps(usage(ts(2026, 11, 11, 12), "m3")) + "\n",
                    encoding="utf-8")
    assert core.collect(ctx).total["requests"] == 2


# ---------------------------------------------------------------- 回归用例
def test_list_mode_handles_unbilled_only_session(tmp_path):
    """--list 曾对 models 为空的会话取 most_common(1)[0] 越界。"""
    ctx = make_ctx(tmp_path, args=make_args(list=True))
    write_session(ctx.root, "mystery", [usage(ts(2026, 11, 11, 10), "g1",
                                              model="unknown-model-x")])
    snap = core.collect(ctx)
    report = core.build_report(ctx, snap)
    assert "未定价" in report


def test_since_filter_keeps_in_range_subagent_with_shared_id(tmp_path):
    """区间外记录不应占用 messageId，把区间内的子 agent 用量挤掉。"""
    ctx = make_ctx(tmp_path, args=make_args(since="2026-11-12"))
    ctx.since = date(2026, 11, 12)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 10, 10), "dup", model="deepseek-v4.1-flash"),
    ])
    write_subagent(ctx.root, "s1", "grid", [
        teammate("grid"),
        usage(ts(2026, 11, 12, 10), "dup", model="deepseek-v4.1-flash"),
    ])
    snap = core.collect(ctx)
    assert snap.total["requests"] == 1
    assert snap.rows[0]["requests"] == 1


def test_sub_file_count_survives_title_filter(tmp_path):
    ctx = make_ctx(tmp_path, args=make_args(title="不存在的标题"))
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    write_subagent(ctx.root, "s1", "ink", [teammate("ink"),
                                           usage(ts(2026, 11, 11, 11), "a1")])
    snap = core.collect(ctx)
    assert snap.rows == []
    assert snap.files == 1 and snap.sub_files == 1


def test_export_includes_subagent_fields(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    write_subagent(ctx.root, "s1", "prism", [teammate("prism"),
                                             usage(ts(2026, 11, 11, 11), "a1")])
    snap = core.collect(ctx)
    ctx.args.csv = str(tmp_path / "o.csv")
    ctx.args.json = str(tmp_path / "o.json")
    core.export_files(ctx, snap, quiet=True)
    head = (tmp_path / "o.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert head.endswith("sub_agents,sub_requests,sub_tokens,sub_cost_cny,other_models,"
                         "credits,credit_records,no_credit_records,"
                         "cost_api_cny,tokens_api,tokens_local,account")
    payload = json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))
    session = payload["sessions"][0]
    assert session["subagents_detail"][0]["name"] == "prism"
    assert payload["total"]["all_models"]["deepseek-v4.1-flash"] == 2


# ---------------------------------------------------------------- 积分
def test_credits_aggregate_and_missing(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10), "m1", credit=1.5),
        usage(ts(2026, 11, 11, 11), "m2"),                 # 没有 credit 字段
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]
    assert row["credit"] == pytest.approx(1.5)
    assert row["credit_records"] == 1
    assert row["no_credit_records"] == 1
    day = snap.daily_total["2026-11-11"]
    assert day["credit"] == pytest.approx(1.5)
    assert day["credit_recs"] == 1 and day["no_credit"] == 1
    assert snap.total["credit"] == pytest.approx(1.5)


def test_zero_credit_is_recorded_not_missing(tmp_path):
    """免费模型的 credit=0 是有效值，不能当成缺记录。"""
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "free", [
        usage(ts(2026, 11, 11, 10), "f1", model="hy4-free", credit=0),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]
    assert row["credit"] == 0
    assert row["credit_records"] == 1
    assert row["no_credit_records"] == 0


def test_credits_include_unpriced_models(tmp_path):
    """积分是平台实际扣减，未定价模型也要计入（与费用口径不同）。"""
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "mystery", [
        usage(ts(2026, 11, 11, 10), "g1", model="unknown-model-x", credit=2.5),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]
    assert row["requests"] == 0 and row["cost"] == 0
    assert row["credit"] == pytest.approx(2.5)
    assert snap.total["credit"] == pytest.approx(2.5)


# ---------------------------------------------------------------- 全部 / 仅平台口径
def test_cost_split_excludes_custom_local(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10), "wb", prompt=1000, hit=1000, out=0, credit=1.0),
        usage(ts(2026, 11, 11, 11), "ext", model="deepseek-flash", prompt=2000,
              hit=0, out=1000, request_model_id="custom-local:deepseek-flash"),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]
    # 11:00 属高峰：命中 0.04、未命中 2.0、输出 8.0 元/百万
    assert row["cost"] == pytest.approx(0.00004 + 0.004 + 0.008, rel=1e-6)
    assert row["cost_wb"] == pytest.approx(0.00004, rel=1e-6)
    assert row["tokens_wb"] == 1000
    assert row["total"] == 4000
    assert snap.total["cost_wb"] == pytest.approx(0.00004, rel=1e-6)


def test_daily_bucket_keeps_both_cost_scopes(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10), "wb", prompt=1000, hit=1000, out=0, credit=1.0),
        usage(ts(2026, 11, 11, 11), "ext", model="deepseek-flash", prompt=0,
              hit=0, out=1000, request_model_id="custom-local:deepseek-flash"),
    ])
    snap = core.collect(ctx)
    day = snap.daily_total["2026-11-11"]
    assert day["cost"] == pytest.approx(0.00004 + 0.008, rel=1e-6)
    assert day["cost_wb"] == pytest.approx(0.00004, rel=1e-6)
    assert day["tokens_wb"] == 1000


# ---------------------------------------------------------------- 日期范围
def test_parse_date_bounds_valid_and_empty():
    assert core.parse_date_bounds("", "") == (None, None)
    assert core.parse_date_bounds("2026-11-01", "2026-11-30") == (
        date(2026, 11, 1), date(2026, 11, 30))
    assert core.parse_date_bounds("2026-11-01", "") == (date(2026, 11, 1), None)
    assert core.parse_date_bounds("", "2026-11-30") == (None, date(2026, 11, 30))


def test_parse_date_bounds_rejects_bad_input():
    with pytest.raises(ValueError, match="--since"):
        core.parse_date_bounds("2026/11/01", "")
    with pytest.raises(ValueError, match="--until"):
        core.parse_date_bounds("", "not-a-date")
    with pytest.raises(ValueError, match="不能晚于"):
        core.parse_date_bounds("2026-11-30", "2026-11-01")


def test_cli_rejects_reversed_date_bounds(tmp_path, monkeypatch, capsys):
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    monkeypatch.setattr(sys, "argv", [
        "token_cost.py", "--root", str(root), "--once", "--offline", "--no-pause",
        "--since", "2026-11-30", "--until", "2026-11-01",
    ])
    assert core.main() == 2
    assert "--since 不能晚于 --until" in capsys.readouterr().out


def test_collect_populates_subagent_daily_buckets(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    write_subagent(ctx.root, "s1", "grid", [
        teammate("grid"),
        usage(ts(2026, 11, 11, 10), "a1", prompt=2000, hit=1000, out=500, credit=3.0),
        usage(ts(2026, 11, 12, 10), "a2", prompt=1000, hit=1000, out=100, credit=1.5),
    ])
    snap = core.collect(ctx)
    days = snap.sub_daily["s1"]["agent-grid"]
    assert set(days) == {"2026-11-11", "2026-11-12"}
    d1 = days["2026-11-11"]
    assert d1["requests"] == 1 and d1["all_requests"] == 1
    assert d1["total"] == 2500 and d1["all_tokens"] == 2500
    assert d1["credit"] == pytest.approx(3.0) and d1["credit_recs"] == 1
    assert d1["models"] == {"deepseek-v4.1-flash": 1}
    assert d1["peak"] == 1 and d1["offpeak"] == 0
    d2 = days["2026-11-12"]
    assert d2["requests"] == 1 and d2["total"] == 1100
    assert d2["credit"] == pytest.approx(1.5)
    # 子 agent 的两天合计仍与顶层统计一致
    sub = snap.subagents["s1"][0]
    assert sub["requests"] == 2
    assert sum(d["total"] for d in days.values()) == sub["total"]
    assert sum(d["cost"] for d in days.values()) == pytest.approx(sub["cost"])
    assert sum(d["credit"] for d in days.values()) == pytest.approx(sub["credit"])


def test_export_json_records_range_bounds(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 10, 10), "m1"),
        usage(ts(2026, 11, 12, 10), "m2"),
    ])
    ctx.since, ctx.until = date(2026, 11, 11), date(2026, 11, 12)
    snap = core.collect(ctx)
    assert snap.total["requests"] == 1
    ctx.args.json = str(tmp_path / "range.json")
    ctx.args.csv = str(tmp_path / "range.csv")
    core.export_files(ctx, snap, quiet=True)
    payload = json.loads((tmp_path / "range.json").read_text(encoding="utf-8"))
    assert payload["since"] == "2026-11-11"
    assert payload["until"] == "2026-11-12"
    assert sorted(payload["daily"]) == ["2026-11-12"]
    assert payload["total"]["requests"] == 1


def test_concurrent_collect_is_thread_safe(tmp_path):
    """扫描线程与导出采集可能并发，文件缓存不得抛出字典变更异常。"""
    import threading

    ctx = make_ctx(tmp_path)
    for i in range(30):
        write_session(ctx.root, f"s{i}", [
            usage(ts(2026, 11, 11, 10), f"m{i}-{j}") for j in range(4)
        ])
    errors: list[Exception] = []
    totals: list[int] = []

    def worker():
        try:
            for _ in range(6):
                totals.append(core.collect(ctx).total["requests"])
        except Exception as exc:  # pragma: no cover - 失败时打印原因
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    assert totals and set(totals) == {120}


# ---------------------------------------------------------------- 任意自然日分时留档
def _hourly_sum(hours: dict, field: str):
    return sum(slot.get(field, 0) for slot in hours.values())


def test_collect_archives_hourly_for_every_day(tmp_path):
    ctx = make_ctx(tmp_path)
    now = datetime.now(CN)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10, 15), "a1", prompt=1000, hit=800, out=100, credit=1.0),
        usage(ts(2026, 11, 11, 10, 45), "a2", prompt=2000, hit=1000, out=500, credit=2.0),
        usage(ts(2026, 11, 11, 20, 5), "a3", model="deepseek-flash", prompt=300,
              hit=0, out=200, request_model_id="custom-local:deepseek-flash"),
        usage(ts(2026, 11, 11, 22, 10), "a4", model="unknown-model-x", prompt=400, credit=3.0),
        usage(ts(2026, 11, 12, 9, 30), "a5", prompt=1500, hit=1000, out=200, credit=1.5),
        usage(int(now.timestamp() * 1000), "a6", prompt=700, hit=500, out=70, credit=0.7),
    ])
    write_session(ctx.root, "s2", [
        usage(ts(2026, 11, 12, 9, 30), "b1", model="deepseek-v4-flash", credit=0.4),
        usage(ts(2026, 11, 12, 9, 59), "b2", prompt=900, hit=600, out=90),
    ])
    snap = core.collect(ctx)

    day1, day2 = "2026-11-11", "2026-11-12"
    # 动态“今天”的记录可能恰逢跨午夜落到前一天，这里只要求至少包含两个固定日期
    assert {day1, day2} <= set(snap.hourly_total_by_day)
    assert len(snap.hourly_total_by_day) <= 3
    assert sorted(snap.hourly_total_by_day[day1]) == [10, 20, 22]
    assert sorted(snap.hourly_total_by_day[day2]) == [9]

    fields = ("requests", "prompt", "hit", "miss", "output", "total", "cost",
              "cost_wb", "tokens_wb", "peak", "offpeak", "credit", "credit_recs", "no_credit")
    for day, day_bucket in snap.daily_total.items():
        for field in fields:
            assert _hourly_sum(snap.hourly_total_by_day[day], field) == pytest.approx(
                day_bucket[field]), (day, field)

    # 10:00 小时桶合并两条记录
    h10 = snap.hourly_total_by_day[day1][10]
    assert h10["requests"] == 2 and h10["prompt"] == 3000
    # 未定价模型的积分仍进入 22:00 小时桶（与日桶口径一致）
    h22 = snap.hourly_total_by_day[day1][22]
    assert h22["credit"] == pytest.approx(3.0) and h22["requests"] == 0
    # 自付 API（custom-local）只计 cost，不计 cost_wb；通用积分/无积分记录只统计平台调用
    h20 = snap.hourly_total_by_day[day1][20]
    assert h20["cost"] > 0 and h20["cost_wb"] == 0.0 and h20["no_credit"] == 0

    # 会话级小时桶与日桶逐项一致
    for sid, days in snap.daily_by_session.items():
        for day, day_bucket in days.items():
            hours = snap.hourly_by_session_day[sid][day]
            for field in ("requests", "prompt", "hit", "miss", "output", "total",
                          "cost", "cost_wb", "tokens_wb", "peak", "offpeak"):
                assert _hourly_sum(hours, field) == pytest.approx(
                    day_bucket[field]), (sid, day, field)

    # 全模型小时留档与 all_daily 一致（含未定价/本地部署模型与积分）
    for sid, days in snap.all_daily_by_session.items():
        for day, slot in days.items():
            hours = snap.all_hourly_by_session_day[sid][day]
            for field in ("requests", "tokens", "credit", "credit_recs", "no_credit"):
                assert _hourly_sum(hours, field) == pytest.approx(slot[field]), (sid, day, field)

    # 兼容字段：当日视图直接引用按日留档里的今天
    assert snap.hourly_total == snap.hourly_total_by_day.get(snap.today, {})
    assert snap.hourly_by_session == {
        sid: days[snap.today] for sid, days in snap.hourly_by_session_day.items()
        if snap.today in days}
    assert snap.all_hourly_by_session == {
        sid: days[snap.today] for sid, days in snap.all_hourly_by_session_day.items()
        if snap.today in days}

    # 导出 JSON 带按日分时桶，小时键为字符串且与日桶合计一致
    ctx.args.json = str(tmp_path / "hours.json")
    core.export_files(ctx, snap, quiet=True)
    payload = json.loads((tmp_path / "hours.json").read_text(encoding="utf-8"))
    assert payload["hourly_today"] == payload["hourly_by_day"].get(snap.today, {})
    assert sorted(payload["hourly_by_day"][day1]) == ["10", "20", "22"]
    assert sum(h["cost"] for h in payload["hourly_by_day"][day1].values()) == pytest.approx(
        payload["daily"][day1]["cost"])


def test_collect_hourly_archive_respects_range_filter(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [
        usage(ts(2026, 11, 11, 10, 0), "m1"),
        usage(ts(2026, 11, 12, 9, 0), "m2", credit=1.0),
        usage(ts(2026, 11, 12, 21, 0), "m3", credit=2.0),
    ])
    ctx.since = ctx.until = date(2026, 11, 12)
    snap = core.collect(ctx)
    assert set(snap.hourly_total_by_day) == {"2026-11-12"}
    assert sorted(snap.hourly_total_by_day["2026-11-12"]) == [9, 21]
    assert set(snap.hourly_by_session_day) == {"s1"}
    assert sorted(snap.hourly_by_session_day["s1"]["2026-11-12"]) == [9, 21]

    ctx.args.json = str(tmp_path / "range_hours.json")
    core.export_files(ctx, snap, quiet=True)
    payload = json.loads((tmp_path / "range_hours.json").read_text(encoding="utf-8"))
    assert list(payload["hourly_by_day"]) == ["2026-11-12"]
    assert list(payload["hourly_by_day"]["2026-11-12"]) == ["9", "21"]
    assert sum(h["requests"] for h in payload["hourly_by_day"]["2026-11-12"].values()) == 2
