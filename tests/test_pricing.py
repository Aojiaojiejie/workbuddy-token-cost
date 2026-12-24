"""多厂商动态定价：价表、模型归属、本机/自付分离、官方页解析与缓存刷新。"""
from __future__ import annotations

import copy
import gzip
import json
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

import token_cost as core

CN = core.CN_TZ


def ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=CN).timestamp() * 1000)


def usage(ts_ms: int, mid: str, model: str = "deepseek-v4.1-flash",
          prompt: int = 1000, hit: int = 800, out: int = 100, credit=None,
          request_model_id: str = "", cache_write: int = 0) -> dict:
    raw = {
        "prompt_tokens": prompt,
        "prompt_cache_hit_tokens": hit,
        "prompt_cache_miss_tokens": prompt - hit,
        "completion_tokens": out,
    }
    if credit is not None:
        raw["credit"] = credit
    if cache_write:
        raw["prompt_cache_write_tokens"] = cache_write
    pd = {"model": model, "messageId": mid, "rawUsage": raw}
    if request_model_id:
        pd["requestModelId"] = request_model_id
    return {"timestamp": ts_ms, "id": mid, "providerData": pd}


def write_session(root, sid: str, records: list[dict]) -> None:
    folder = root / "projects" / "p"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{sid}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8")


def make_ctx(root, **over) -> core.Context:
    args = SimpleNamespace(title="", include_pro=False, all_models=False, peak="auto",
                           exclude_current=False, top=0, list=False, csv="", json="",
                           offline=True, price_refresh=0, watch=0.0, count=0)
    ctx = core.Context(
        args=args, root=root, price_book=copy.deepcopy(core.BUILTIN_PRICE_BOOK),
        price_source="test", price_time=0.0, meta={}, meta_note=None,
        active_ids=set(), excluded_active=set(), since=None, until=None,
        holidays=set(),
    )
    for k, v in over.items():
        setattr(ctx, k, v)
    return ctx


# ---------------------------------------------------------------- 内置价表
def test_builtin_price_book_is_valid():
    for key, entry in core.BUILTIN_PRICE_BOOK.items():
        clean = core._clean_entry(entry)
        assert clean is not None, key
        assert clean["hit"] < clean["miss"] < clean["out"]
    assert "peak" in core.BUILTIN_PRICE_BOOK["deepseek-flash"]
    assert "peak" in core.BUILTIN_PRICE_BOOK["deepseek-v4-pro"]
    assert "peak" not in core.BUILTIN_PRICE_BOOK["glm-5.3-flash"]
    assert core.BUILTIN_PRICE_BOOK["kimi-k3.2-flash"]["cache_write"] == {"5m": 2.0, "1h": 4.0}
    for key in ("glm-5.3-flash", "minimax-m4", "hy4-flash", "hy3"):
        assert "peak" not in core.BUILTIN_PRICE_BOOK[key]


def test_model_aliases_and_classification():
    assert core.canonical_model("fast-model") == "deepseek-flash"
    assert core.canonical_model("deepseek-v4.1-flash") == "deepseek-flash"
    assert core.canonical_model("hy4-free") == "hy4-flash"
    assert core.canonical_model("hy4-flash-free") == "hy4-flash"
    assert core.canonical_model("hy4.1-flash-free") == "hy4.1-flash"
    endpoints = {
        "deepseek-flash": {"id": "deepseek-flash", "local": False},
        "qwen4-35b-a3b": {"id": "qwen4-35b-a3b", "local": True},
    }
    assert core.classify_model("deepseek-v4.1-flash", "fast-model", endpoints) == (
        "platform", "deepseek-flash")
    assert core.classify_model("deepseek-flash", "custom-local:deepseek-flash", endpoints) == (
        "self_api", "deepseek-flash")
    assert core.classify_model("qwen4-35b-a3b-x", "custom-local:qwen4-35b-a3b", endpoints) == (
        "local", "qwen4-35b-a3b")
    assert core.classify_model("deepseek-flash", "custom-local:gone", endpoints) == (
        "self_api", "gone")
    # 本地主机识别：末尾点、单标签主机名、私网/回环算本地；公网域名/公网 IP 不算
    for host in ("localhost", "localhost.", "myhost", "127.0.0.1", "::1", "192.168.1.9",
                 "10.0.0.2", "172.16.5.1", "box.local", "app.localhost"):
        assert core._is_local_host(host), host
    for host in ("api.deepseek.com", "8.8.8.8", "1.1.1.1", ""):
        assert not core._is_local_host(host), host


# ---------------------------------------------------------------- 动态计价 / 中途换模型
def test_mixed_models_in_one_session_priced_per_record(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "mix", [
        usage(ts(2026, 11, 11, 10), "m1", model="deepseek-v4.1-flash",
              prompt=1_000_000, hit=800_000, out=100_000, credit=1.0),
        usage(ts(2026, 11, 11, 10), "m2", model="glm-5.3-flash",
              prompt=1_000_000, hit=500_000, out=200_000, credit=1.0),
        usage(ts(2026, 11, 11, 20), "m3", model="deepseek-v4-pro",
              prompt=1_000_000, hit=500_000, out=100_000, credit=1.0),
        usage(ts(2026, 11, 11, 10), "m4", model="kimi-k3.2-flash",
              prompt=1_000_000, hit=500_000, out=100_000, credit=1.0, cache_write=200_000),
        usage(ts(2026, 11, 11, 10), "m5", model="hy4-free",
              prompt=1_000_000, hit=0, out=100_000, credit=0),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]

    flash = 0.8 * 0.04 + 0.2 * 2.0 + 0.1 * 8.0            # 10:00 高峰 1.232
    glm = 0.5 * 0.23 + 0.5 * 0.8 + 0.2 * 2.8              # 固定价 1.075
    pro = 0.5 * 0.15 + 0.5 * 4.5 + 0.1 * 13.5             # 20:00 闲时 3.675
    kimi = 0.5 * 0.04 + 0.5 * 2.0 + 0.1 * 8.0 + 0.2 * 2.0  # 含缓存写入 2.22
    hy = 1.0 * 0.5 + 0.1 * 2.0                            # hy4-free -> hy4-flash 0.7
    total = flash + glm + pro + kimi + hy

    assert row["requests"] == 5
    assert row["cost"] == pytest.approx(total, rel=1e-9)
    assert row["cost_wb"] == pytest.approx(total, rel=1e-9)
    assert row["cost_api"] == 0.0
    assert row["peak_requests"] == 4 and row["offpeak_requests"] == 1
    assert snap.total["cost"] == pytest.approx(total, rel=1e-9)
    assert snap.total["requests"] == 5
    # 同一天日桶与小时桶合计一致；10 点包含 4 个模型，20 点仅 v4-pro
    day = snap.daily_total["2026-11-11"]
    assert day["cost"] == pytest.approx(total, rel=1e-9)
    h10 = snap.hourly_total_by_day["2026-11-11"][10]
    h20 = snap.hourly_total_by_day["2026-11-11"][20]
    assert h10["cost"] == pytest.approx(flash + glm + kimi + hy, rel=1e-9)
    assert h20["cost"] == pytest.approx(pro, rel=1e-9)
    assert h10["requests"] == 4 and h20["requests"] == 1
    assert sum(s["cost"] for s in snap.hourly_total_by_day["2026-11-11"].values()) == \
        pytest.approx(day["cost"])
    assert set(row["all_models"]) == {"deepseek-v4.1-flash", "glm-5.3-flash",
                                      "deepseek-v4-pro", "kimi-k3.2-flash", "hy4-free"}
    assert not row["unpriced"]


def test_peak_mode_affects_only_deepseek(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s", [
        usage(ts(2026, 11, 11, 10), "m1", model="deepseek-v4.1-flash",
              prompt=1_000_000, hit=1_000_000, out=0, credit=1.0),
        usage(ts(2026, 11, 11, 10), "m2", model="glm-5.3-flash",
              prompt=1_000_000, hit=1_000_000, out=0, credit=1.0),
    ])
    auto = core.collect(ctx).rows[0]["cost"]
    ctx.args.peak = "off"
    off = core.collect(ctx).rows[0]["cost"]
    # DS 从高峰 0.04 降到闲时 0.02；GLM 固定 0.23 不随峰谷变化
    assert auto == pytest.approx(0.04 + 0.23)
    assert off == pytest.approx(0.02 + 0.23)


def test_unpriced_model_excluded_and_all_models_estimates(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s", [
        usage(ts(2026, 11, 11, 20), "m1", model="deepseek-v4.1-flash",
              prompt=1_000_000, hit=0, out=0, credit=1.0),
        usage(ts(2026, 11, 11, 20), "m2", model="mystery-x",
              prompt=1_000_000, hit=0, out=0, credit=1.0),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]
    assert row["requests"] == 1
    assert row["cost"] == pytest.approx(1.0)         # 闲时未命中 1.0 元/M
    assert list(row["unpriced"]) == ["mystery-x"]
    assert snap.excluded["s"]["mystery-x"]["tokens"] == 1_000_000

    ctx.args.all_models = True
    snap2 = core.collect(ctx)
    row2 = snap2.rows[0]
    assert row2["requests"] == 2
    assert row2["cost"] == pytest.approx(2.0)        # 未定价模型按 Flash 兜底估算
    assert list(row2["estimated"]) == ["mystery-x"]
    assert not row2["unpriced"]
    report = core.build_report(ctx, snap2)
    assert any(line.startswith("+") for line in report.splitlines())
    assert "+ 标记的会话含未定价模型，已按 Flash 价估算" in report


# ---------------------------------------------------------------- 本机 / 自付 API 分离
def test_local_vs_self_api_vs_platform(tmp_path):
    ctx = make_ctx(tmp_path)
    (ctx.root / "models.json").write_text(json.dumps([
        {"id": "deepseek-flash", "name": "DeepSeek-V4.1-Flash", "vendor": "DeepSeek",
         "url": "https://api.deepseek.com", "apiKey": "sk-should-never-be-used"},
        {"id": "qwen4-35b-a3b", "name": "qwen4-35b-a3b", "vendor": "Custom",
         "url": "http://127.0.0.1:18180", "apiKey": "local-dummy"},
        {"id": "lan-model", "name": "lan", "vendor": "Custom",
         "url": "http://192.168.1.9:8000/v1"},
    ]), encoding="utf-8")
    ctx.endpoints = core.load_model_endpoints(ctx.root)
    assert ctx.endpoints["deepseek-flash"]["local"] is False
    assert ctx.endpoints["qwen4-35b-a3b"]["local"] is True
    assert ctx.endpoints["lan-model"]["local"] is True
    assert "apiKey" not in ctx.endpoints["deepseek-flash"]
    assert "sk-should-never-be-used" not in json.dumps(ctx.endpoints)

    write_session(ctx.root, "s", [
        usage(ts(2026, 11, 11, 10), "p1", model="deepseek-v4.1-flash",
              prompt=1_000_000, hit=1_000_000, out=0, credit=1.0),
        usage(ts(2026, 11, 11, 10), "a1", model="deepseek-flash",
              prompt=1_000_000, hit=0, out=100_000,
              request_model_id="custom-local:deepseek-flash"),
        usage(ts(2026, 11, 11, 10), "l1", model="qwen4-35b-a3b-custom-qwen4-ud-iq4-xs",
              prompt=1_000_000, hit=0, out=100_000,
              request_model_id="custom-local:qwen4-35b-a3b"),
        usage(ts(2026, 11, 11, 10), "u1", model="custom-local:qwen3.5",
              prompt=1000, hit=0, out=100,
              request_model_id="custom-local:qwen3.5"),
    ])
    snap = core.collect(ctx)
    row = snap.rows[0]

    platform = 1.0 * 0.04                                  # 平台 Flash 高峰命中
    self_api = 1.0 * 2.0 + 0.1 * 8.0                       # 自付 API DeepSeek 高峰未命中+输出
    assert row["cost"] == pytest.approx(platform + self_api, rel=1e-9)
    assert row["cost_wb"] == pytest.approx(platform, rel=1e-9)
    assert row["cost_api"] == pytest.approx(self_api, rel=1e-9)
    assert row["tokens_wb"] == 1_000_000
    # 自付端点含未登记的 custom-local:qwen3.5（1100 tokens，未定价仅统计）
    assert row["tokens_api"] == 1_101_100
    assert row["tokens_local"] == 1_100_000
    assert row["requests"] == 3                             # 本地部署也计数（成本 0）
    # 未在 models.json 中登记的 custom-local 端点保持未定价，只统计标注
    assert list(row["unpriced"]) == ["custom-local:qwen3.5"]

    day = snap.daily_total["2026-11-11"]
    assert day["cost_wb"] == pytest.approx(platform, rel=1e-9)
    assert day["cost_api"] == pytest.approx(self_api, rel=1e-9)
    assert day["tokens_local"] == 1_100_000
    hour = snap.hourly_total_by_day["2026-11-11"][10]
    assert hour["cost_api"] == pytest.approx(self_api, rel=1e-9)
    assert hour["cost"] == pytest.approx(platform + self_api, rel=1e-9)


def test_load_model_endpoints_bad_file_returns_empty(tmp_path):
    (tmp_path / "models.json").write_text("{bad json", encoding="utf-8")
    assert core.load_model_endpoints(tmp_path) == {}
    assert core.load_model_endpoints(tmp_path / "missing") == {}


# ---------------------------------------------------------------- 官方页解析（离线夹具）
DEEPSEEK_FIXTURE = """
<table>
<tr><td colspan="3">模型</td><td>deepseek-flash<sup>(1)</sup></td><td>deepseek-v4-pro</td></tr>
<tr><td rowspan="6">价格<sup>(2)</sup></td><td>百万tokens输入<br>（缓存命中）</td><td>空闲时段</td><td>0.02元</td><td>0.15元</td></tr>
<tr><td>高峰时段</td><td>0.04元</td><td>0.30元</td></tr>
<tr><td>百万tokens输入<br>（缓存未命中）</td><td>空闲时段</td><td>1元</td><td>4.5元</td></tr>
<tr><td>高峰时段</td><td>2元</td><td>9.0元</td></tr>
<tr><td>百万tokens输出</td><td>空闲时段</td><td>4元</td><td>13.5元</td></tr>
<tr><td>高峰时段</td><td>8元</td><td>27.0元</td></tr>
</table><table><tr><td>Search API</td><td>空闲时段</td></tr></table>
"""

ZHIPU_FIXTURE = """
<table><tr><th>模型名称</th><th>上下文</th><th>输入</th><th>输出</th><th>缓存存储</th><th>缓存命中</th></tr>
<tr><td>GLM-5.3-Flash</td><td>1M</td><td>0.8</td><td>2.8</td><td>限时免费</td><td>0.23</td><td>文本</td></tr>
<tr><td>GLM-4.7-Flash</td><td>200K</td><td>免费</td><td>免费</td><td>限时免费</td><td>免费</td></tr>
<tr><td>GLM-5.1</td><td>输入长度 [0, 32K)</td><td>6</td><td>24</td><td>限时免费</td><td>1.3</td></tr>
<tr><td>GLM-5.1</td><td>输入长度 ≥32K</td><td>8</td><td>28</td><td>限时免费</td><td>2</td></tr>
<tr><td>GLM-9</td><td>32K</td><td>6</td><td>24</td><td>限时免费</td><td>1.3</td></tr>
<tr><td>GLM-9</td><td>输入长度 ≥32K</td><td>8</td><td>28</td><td>限时免费</td><td>2</td></tr>
<tr><td>GLM-10</td><td>32K</td><td>6</td><td>24</td><td>限时免费</td><td>1.3</td></tr>
<tr><td>GLM-10</td><td>128K</td><td>8</td><td>28</td><td>限时免费</td><td>2</td></tr>
</table>
"""

KIMI_FIXTURE = """
rows:[[_jsx(_components.a,{href:`/x`,children:`kimi-k3.2-flash`}),`¥2.00 / MTok`,`¥8.00 / MTok`,`¥0.04 / MTok`,`¥2.00 / MTok`,`¥4.00 / MTok`],
[_jsx(_components.a,{href:`/y`,children:`kimi-k3`}),`¥20.00 / MTok`,`¥100.00 / MTok`,`¥2.00 / MTok`,`¥20.00 / MTok`,`¥40.00 / MTok`]]
"""

MINIMAX_FIXTURE = """
### 官方模型

| **模型** | **输入价格** | **输出价格** | **缓存读取** |
| :- | :-: | :-: | :-: |
| **MiniMax-M4** | 5.00 | 20.00 | 0.30 |
| **MiniMax-M3.1-Flash** | 1.00 | 4.00 | 0.10 |

### 三方模型

| **模型** | **输入价格** | **输出价格** | **缓存读取** |
| :- | :-: | :-: | :-: |
| **DeepSeek-Flash**（空闲） | 1.00 | 4.00 | 0.02 |
"""


def _tencent_row(cells: list[str]) -> str:
    tds = "".join(f'<td><span data-slate-string="true">{c}</span></td>' for c in cells)
    return f"<tr>{tds}</tr>"


TENCENT_FIXTURE = "<table>" + "".join([
    _tencent_row(["模型名称", "model（调用参数）", "条件", "峰谷计费", "推理输入",
                  "推理输出", "缓存命中", "缓存写入-5min", "缓存写入-1h"]),
    _tencent_row(["Hy4 flash", "hy4-flash", "-", "-", "0.5", "2", "0.02", "-", "-"]),
    _tencent_row(["Hy3", "hy3", "-", "-", "1", "4", "0.25", "-", "-"]),
    _tencent_row(["DeepSeek-V4.1-Flash", "deepseek-v4.1-flash", "-", "空闲时段",
                  "1", "4", "0.02", "-", "-"]),
    _tencent_row(["Hy4", "-", "3", "9", "0.15"]),
]) + "</table>"


def test_official_page_parsers_with_fixtures():
    ds = core.parse_deepseek_prices(DEEPSEEK_FIXTURE)
    assert ds["deepseek-flash"] == {
        "hit": 0.02, "miss": 1.0, "out": 4.0,
        "peak": {"hit": 0.04, "miss": 2.0, "out": 8.0}}
    assert ds["deepseek-v4-pro"]["peak"] == {"hit": 0.30, "miss": 9.0, "out": 27.0}

    zp = core.parse_zhipu_prices(ZHIPU_FIXTURE)
    assert zp == {"glm-5.3-flash": {"hit": 0.23, "miss": 0.8, "out": 2.8}}
    assert "glm-5.1" not in zp                      # 输入长度阶梯模型整体跳过，不取首档冒充平铺价
    assert "glm-9" not in zp and "glm-10" not in zp  # 首行单值但同名多行同样按阶梯跳过
    assert "glm-4.7-flash" not in zp                # 免费行不参与计价

    km = core.parse_kimi_prices(KIMI_FIXTURE)
    assert km["kimi-k3.2-flash"] == {
        "hit": 0.04, "miss": 2.0, "out": 8.0,
        "cache_write": {"5m": 2.0, "1h": 4.0}}

    mm = core.parse_minimax_prices(MINIMAX_FIXTURE)
    assert mm == {
        "minimax-m4": {"hit": 0.3, "miss": 5.0, "out": 20.0},
        "minimax-m3.1-flash": {"hit": 0.1, "miss": 1.0, "out": 4.0}}
    # 三方模型行不得进入 MiniMax 价表
    assert all(k.startswith("minimax-") for k in mm)

    tc = core.parse_tencent_prices(TENCENT_FIXTURE)
    assert tc == {
        "hy4-flash": {"hit": 0.02, "miss": 0.5, "out": 2.0},
        "hy3": {"hit": 0.25, "miss": 1.0, "out": 4.0}}
    # 只取腾讯自有 hy* 行，忽略同页第三方 DeepSeek 与 5 列批量价行
    assert all(k.startswith("hy") for k in tc)


@pytest.mark.parametrize("fn,text", [
    (core.parse_deepseek_prices, "<html>no table</html>"),
    (core.parse_zhipu_prices, "<html></html>"),
    (core.parse_kimi_prices, "nothing"),
    (core.parse_minimax_prices, "### 三方模型\n| a |"),
    (core.parse_tencent_prices, "<table><tr><td>x</td></tr></table>"),
])
def test_parsers_raise_on_unrecognized_page(fn, text):
    with pytest.raises(ValueError):
        fn(text)


# ---------------------------------------------------------------- 价表刷新与缓存
def _fake_fetchers(monkeypatch, overrides=None):
    overrides = overrides or {}
    base = copy.deepcopy(core.BUILTIN_PRICE_BOOK)

    def fake(vendor, timeout=10.0):
        if vendor in overrides:
            val = overrides[vendor]
            if isinstance(val, Exception):
                raise val
            return val
        return {k: copy.deepcopy(v) for k, v in base.items() if v["vendor"] == vendor}

    monkeypatch.setattr(core, "fetch_vendor_prices", fake)


def test_refresh_price_book_partial_failure_and_cache(tmp_path, monkeypatch):
    new_ds = {
        "deepseek-flash": {"vendor": "deepseek", "hit": 0.03, "miss": 1.2, "out": 4.8,
                           "peak": {"hit": 0.06, "miss": 2.4, "out": 9.6}},
        "deepseek-v4-pro": {"vendor": "deepseek", "hit": 0.16, "miss": 4.8, "out": 14.0},
    }
    _fake_fetchers(monkeypatch, {"deepseek": new_ds,
                                 "zhipu": RuntimeError("boom"),
                                 "minimax": TimeoutError("timeout")})
    cache = tmp_path / "pricing_cache.json"
    base = copy.deepcopy(core.BUILTIN_PRICE_BOOK)
    res = core.refresh_price_book(base, cache_path=cache, timeout=1.0)
    assert res["ok"] == 3 and res["failed"] == 2
    assert res["book"]["deepseek-flash"]["hit"] == 0.03
    # 失败厂商保留原价
    assert res["book"]["glm-5.3-flash"] == base["glm-5.3-flash"]
    assert res["book"]["minimax-m4"] == base["minimax-m4"]
    failed = {v["id"]: v for v in res["vendors"] if not v["ok"]}
    assert set(failed) == {"zhipu", "minimax"}
    assert "boom" in failed["zhipu"]["error"]
    assert "定价更新：3/5 家成功" in core.refresh_summary_text(res)

    assert cache.exists()
    book, source, updated = core.load_price_book(cache_path=cache)
    assert updated > 0 and "在线更新于" in source
    assert book["deepseek-flash"]["hit"] == 0.03
    assert book["glm-5.3-flash"] == base["glm-5.3-flash"]
    # 离线模式忽略缓存
    offline_book, offline_src, offline_ts = core.load_price_book(use_cache=False, cache_path=cache)
    assert offline_book["deepseek-flash"]["hit"] == 0.02
    assert offline_ts == 0.0 and "离线" in offline_src


def test_refresh_price_book_all_failed_keeps_cache_untouched(tmp_path, monkeypatch):
    _fake_fetchers(monkeypatch, {v: RuntimeError("down") for v in core.VENDOR_SOURCES})
    cache = tmp_path / "pricing_cache.json"
    cache.write_text('{"sentinel": true}', encoding="utf-8")
    base = copy.deepcopy(core.BUILTIN_PRICE_BOOK)
    res = core.refresh_price_book(base, cache_path=cache, timeout=1.0)
    assert res["ok"] == 0 and res["failed"] == 5
    assert res["book"] == base
    assert res["cache_saved"] is False
    assert cache.read_text(encoding="utf-8") == '{"sentinel": true}'
    assert all(not v["ok"] and v["error"] for v in res["vendors"])
    assert "0/5 家成功" in core.refresh_summary_text(res)


def test_load_price_book_handles_corrupt_and_invalid_entries(tmp_path):
    cache = tmp_path / "cache.json"
    cache.write_text("{not json", encoding="utf-8")
    book, source, updated = core.load_price_book(cache_path=cache)
    assert book == core.BUILTIN_PRICE_BOOK and updated == 0.0 and "内置" in source

    cache.write_text(json.dumps({
        "schema": 1, "updated_at": 1700000000.0,
        "models": {
            "glm-5.3-flash": {"vendor": "zhipu", "hit": 0.5, "miss": 0.9, "out": 3.0},
            "bad-model": {"vendor": "zhipu", "hit": 5, "miss": 1, "out": 2},
            "bad-vendor": {"vendor": "nope", "hit": 0.1, "miss": 1, "out": 2},
        }}), encoding="utf-8")
    book2, source2, ts2 = core.load_price_book(cache_path=cache)
    assert ts2 > 0 and "本地价表" in source2
    assert book2["glm-5.3-flash"]["hit"] == 0.5
    assert "bad-model" not in book2 and "bad-vendor" not in book2


def test_default_cache_path_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "x" / "p.json"))
    assert core.price_cache_path() == tmp_path / "x" / "p.json"


def test_refresh_rejects_invalid_entries(tmp_path, monkeypatch):
    _fake_fetchers(monkeypatch, {"zhipu": {"glm-5.3-flash": {
        "hit": -1, "miss": 0.8, "out": 2.8}}})
    base = copy.deepcopy(core.BUILTIN_PRICE_BOOK)
    res = core.refresh_price_book(base, cache_path=tmp_path / "c.json", timeout=1.0)
    assert res["ok"] == 4 and res["failed"] == 1
    assert res["book"]["glm-5.3-flash"] == base["glm-5.3-flash"]
    bad = next(v for v in res["vendors"] if v["id"] == "zhipu")
    assert bad["ok"] is False and "非法价格条目" in bad["error"]


def test_fetch_vendor_prices_rejects_invalid_entry(monkeypatch):
    monkeypatch.setattr(core, "_http_get_text", lambda url, timeout=10.0: "stub")
    monkeypatch.setitem(core.VENDOR_PARSERS, "deepseek",
                        lambda text: {"deepseek-flash": {"hit": -1, "miss": 1.0, "out": 4.0}})
    with pytest.raises(ValueError, match="非法价格条目"):
        core.fetch_vendor_prices("deepseek", timeout=1)


@pytest.mark.parametrize("bad_ts", [float("nan"), float("inf"), float("-inf"),
                                    1e300, -1, "bad", None, True])
def test_load_price_book_tolerates_invalid_timestamp(tmp_path, bad_ts):
    cache = tmp_path / "cache.json"
    cache.write_text(json.dumps({
        "schema": 1, "updated_at": bad_ts,
        "models": {"glm-5.3-flash": {"vendor": "zhipu", "hit": 0.5, "miss": 0.9, "out": 3.0}},
    }), encoding="utf-8")
    book, source, updated = core.load_price_book(cache_path=cache)
    assert updated == 0.0
    assert book["glm-5.3-flash"]["hit"] == 0.5        # 有效模型仍合并
    assert "更新时间无效" in source


class _FakeResp:
    def __init__(self, body: bytes, ctype: str = "text/html", enc: str = "",
                 status: int = 200):
        self._body = body
        self.status = status
        self.headers = {"Content-Type": ctype, "Content-Encoding": enc}

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_http_get_text_checks_and_gzip(monkeypatch):
    def run(resp, max_bytes=4096):
        monkeypatch.setattr(core.urllib.request, "urlopen",
                            lambda req, timeout=None: resp)
        return core._http_get_text("https://example.invalid", timeout=1, max_bytes=max_bytes)

    assert run(_FakeResp(gzip.compress("中文".encode()), enc="gzip")) == "中文"
    with pytest.raises(ValueError, match="HTTP 500"):
        run(_FakeResp(b"x", status=500))
    with pytest.raises(ValueError, match="非文本"):
        run(_FakeResp(b"x", ctype="application/octet-stream"))
    with pytest.raises(ValueError, match="上限"):
        run(_FakeResp(b"a" * 5000))
    with pytest.raises(ValueError, match="上限"):
        run(_FakeResp(gzip.compress(b"\0" * 200_000), enc="gzip"))
    with pytest.raises(ValueError, match="解压失败"):
        run(_FakeResp(gzip.compress(b"x" * 1000)[:12], enc="gzip"))


def test_subagent_file_cache_is_retained_between_collects(tmp_path):
    ctx = make_ctx(tmp_path)
    write_session(ctx.root, "s1", [usage(ts(2026, 11, 11, 10), "m1")])
    sub_dir = ctx.root / "projects" / "p" / "s1" / "subagents"
    sub_dir.mkdir(parents=True)
    rows = [
        {"type": "message", "role": "user",
         "content": [{"type": "input_text", "text": "go"}]},
        usage(ts(2026, 11, 11, 11), "a1", prompt=2000, hit=1000, out=500),
    ]
    sub_file = sub_dir / "agent-grid.jsonl"
    sub_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                        encoding="utf-8")
    core.collect(ctx)
    label_keys = [k for k in core._FILE_CACHE
                  if str(ctx.root) in k and k.endswith("|label")]
    assert label_keys
    core.collect(ctx)
    assert all(k in core._FILE_CACHE for k in label_keys)
    for k in [k for k in core._FILE_CACHE if str(ctx.root) in k]:
        core._FILE_CACHE.pop(k, None)


# ---------------------------------------------------------------- CLI
def test_cli_pricing_flags(tmp_path, monkeypatch, capsys):
    args = core.build_parser().parse_args([])
    assert args.update_pricing is False and args.offline is False
    args2 = core.build_parser().parse_args(["--once", "--update-pricing"])
    assert args2.update_pricing is True
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    monkeypatch.setattr("sys.argv", ["token_cost.py", "--root", str(root), "--once",
                                     "--offline", "--update-pricing", "--no-pause"])
    assert core.main() == 2
    assert "--offline 与 --update-pricing 不能同时使用" in capsys.readouterr().out


def test_cli_update_pricing_calls_refresh_and_prints(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv(core.PRICE_CACHE_ENV, str(tmp_path / "cli_cache.json"))
    root = tmp_path / "wb"
    (root / "projects").mkdir(parents=True)
    called = {}

    def fake_refresh(book, cache_path=None, timeout=10.0):
        called["book"] = book
        return {"ok": 5, "failed": 0, "models": len(book), "updated_at": 0.0,
                "vendors": [{"id": v, "name": n, "ok": True, "count": 1,
                             "error": "", "url": ""}
                            for v, (n, _) in core.VENDOR_SOURCES.items()],
                "book": book, "cache_saved": True, "cache_error": ""}

    monkeypatch.setattr(core, "refresh_price_book", fake_refresh)
    monkeypatch.setattr(core, "load_session_meta", lambda p: ({}, None))
    monkeypatch.setattr(core, "load_active_ids", lambda p: set())
    monkeypatch.setattr(sys, "argv", ["token_cost.py", "--root", str(root), "--once",
                                      "--update-pricing", "--no-pause"])
    assert core.main() == 0
    out = capsys.readouterr().out
    assert called and "定价更新：5/5 家成功" in out
    assert "按实际模型动态计价" in out
