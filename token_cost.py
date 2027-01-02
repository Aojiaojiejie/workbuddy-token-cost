#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WorkBuddy 会话 Token 用量统计与费用换算工具。

数据源（只读，不写入任何 WorkBuddy 文件）:
  ~/.workbuddy/projects/*/*.jsonl   逐请求 providerData.rawUsage
  ~/.workbuddy/workbuddy.db        sessions 表（标题 / 模型 / 状态）
  ~/.workbuddy/sessions/*.json     当前活跃窗口 ID（可用 --exclude-current 排除）
  ~/.workbuddy/models.json         自定义端点（区分本地部署与自付 API，不读取 apiKey）

定价源: 各模型厂商官方定价页（DeepSeek / 智谱 / Kimi / MiniMax / 腾讯混元），
  仅在手动点击“更新定价”或 CLI --update-pricing 时联网拉取并缓存到本地；
  离线或拉取失败时回落到内置价表。按记录的实际模型动态计价，DeepSeek 分峰谷价，
  Kimi 另含缓存写入，其余厂商按缓存命中/未命中/输出三档。价格单位：元 / 百万 tokens。

运行模式:
  默认（双击 exe）        持续实时刷新：每 3 秒重扫一次，控制台原地重绘，Ctrl+C 退出
  --watch [秒]            同上，但可自定义刷新间隔
  --once                  只扫描一次，输出报告后退出（供脚本/管道使用）
"""

from __future__ import annotations

import argparse
import copy
import csv
import gzip
import html as html_lib
import io
import ipaddress
import json
import math
import os
import queue
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.request
import zlib
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

VERSION = "7.0.0"
# 近 24 小时分时子窗口：窗口长度与区间桶宽（5 分钟 → 288 个时段，精确到具体分钟区间）
WINDOW24_SPAN_MS = 24 * 3600 * 1000
WINDOW24_BUCKET_MS = 5 * 60 * 1000
# 使用报告「使用总时长」：会话活动事件相邻间隔 <= 该秒数视为连续，超过则断开；
# 工具执行 call→result 无论多长整段计入，跨会话/子 agent 取墙钟并集
USAGE_IDLE_GAP_SECONDS = 300
PRICING_URL = "https://api-docs.deepseek.com/zh-cn/quick_start/pricing"
CN_TZ = timezone(timedelta(hours=8))
# 腾讯混元页面解压后约 4.8 MB；上限挡住异常超大响应，同时容纳该页
MAX_PRICING_BYTES = 12 * 1024 * 1024
USER_AGENT = f"Mozilla/5.0 (compatible; WorkBuddyTokenCost/{VERSION})"
PRICE_CACHE_ENV = "WORKBUDDY_TOKEN_COST_PRICING_CACHE"

# 各厂商官方定价页（只取模型厂商自有模型，第三方部署价不进入价表）
ZHIPU_PRICING_URL = "https://docs.bigmodel.cn/cn/guide/start/pricing"
KIMI_PRICING_URL = "https://platform.kimi.com/docs/pricing/chat"
MINIMAX_PRICING_URL = "https://platform.minimax.cn/docs/pricing/overview.md"
TENCENT_PRICING_URL = "https://cloud.tencent.com/document/product/1823/130055"

# 价条目：hit=缓存命中输入，miss=缓存未命中输入，out=输出（元/百万 tokens）
# 特例：仅 DeepSeek 带 peak（高峰价）；仅 Kimi 带 cache_write（5min/1h，元/百万 tokens）
# 内置价表快照 2026-12-24，在线更新失败或离线时使用
BUILTIN_PRICE_BOOK = {
    "deepseek-flash": {
        "vendor": "deepseek", "hit": 0.02, "miss": 1.0, "out": 4.0,
        "peak": {"hit": 0.04, "miss": 2.0, "out": 8.0},
    },
    "deepseek-v4-pro": {
        "vendor": "deepseek", "hit": 0.15, "miss": 4.5, "out": 13.5,
        "peak": {"hit": 0.30, "miss": 9.0, "out": 27.0},
    },
    "glm-5.3-flash": {"vendor": "zhipu", "hit": 0.23, "miss": 0.8, "out": 2.8},
    "glm-5.3": {"vendor": "zhipu", "hit": 2.0, "miss": 8.0, "out": 28.0},
    "glm-5.4": {"vendor": "zhipu", "hit": 2.0, "miss": 8.0, "out": 28.0},
    "kimi-k3.2-flash": {
        "vendor": "kimi", "hit": 0.04, "miss": 2.0, "out": 8.0,
        "cache_write": {"5m": 2.0, "1h": 4.0},
    },
    "minimax-m3.1-flash": {"vendor": "minimax", "hit": 0.10, "miss": 1.0, "out": 4.0},
    "minimax-m4": {"vendor": "minimax", "hit": 0.30, "miss": 5.0, "out": 20.0},
    "minimax-m4-highspeed": {"vendor": "minimax", "hit": 0.60, "miss": 10.0, "out": 40.0},
    "hy4-flash": {"vendor": "tencent", "hit": 0.02, "miss": 0.5, "out": 2.0},
    "hy4": {"vendor": "tencent", "hit": 0.30, "miss": 6.0, "out": 18.0},
    "hy3": {"vendor": "tencent", "hit": 0.25, "miss": 1.0, "out": 4.0},
}

# 日志里的模型名/WorkBuddy 别名 -> 官方价表模型名（仅列出与官方名不同的）
MODEL_ALIASES = {
    "deepseek-v4.1-flash": "deepseek-flash",
    "deepseek-v4-flash": "deepseek-flash",
    "deepseek-v4-flash-vision-exp": "deepseek-flash",
    "deepseek-v4.1-flash-1214": "deepseek-flash",
    "fast-model": "deepseek-flash",
    "hy4-free": "hy4-flash",
    "hy4-flash-free": "hy4-flash",
    "hy4flash-free": "hy4-flash",
    "hy4free": "hy4-flash",
    # 官方价页暂无 hy4.1-flash 独立行，映射后保持未定价（仅标注），拿到官方价再补
    "hy4.1-flash-free": "hy4.1-flash",
}
VENDOR_NAMES = {"deepseek": "DeepSeek", "zhipu": "智谱", "kimi": "Kimi",
                "minimax": "MiniMax", "tencent": "腾讯混元"}
VENDOR_SOURCES = {
    "deepseek": ("DeepSeek", PRICING_URL),
    "zhipu": ("智谱", ZHIPU_PRICING_URL),
    "kimi": ("Kimi", KIMI_PRICING_URL),
    "minimax": ("MiniMax", MINIMAX_PRICING_URL),
    "tencent": ("腾讯混元", TENCENT_PRICING_URL),
}
# --all-models 时未定价模型的估算兜底直接复用 deepseek-flash 条目


def setup_console() -> None:
    """保证 Windows 控制台能正确显示中文。"""
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def enable_vt_mode() -> bool:
    """启用 Windows 控制台的 ANSI 转义序列，用于原地重绘。"""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        handle = k.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = wintypes.DWORD()
        if not k.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(k.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


# 单条记录 token 上限（1 万亿）：挡住畸形超大整数在费用换算/报表格式化时溢出。
MAX_TOKENS_PER_REQUEST = 1_000_000_000_000
# 单百万 token 价格上限（100 万元）：极端有限价叠加大量 token 会产生 inf 费用。
MAX_PRICE_PER_MILLION = 1_000_000.0
# 单条记录积分上限（1 万亿）：畸形超大 credit 相加会把积分合计推成 inf（导出成非法 JSON Infinity）。
MAX_CREDIT_PER_RECORD = 1_000_000_000_000.0
# 实时刷新间隔允许范围（秒），与 GUI Scanner 一致：过小忙等，过大 time.sleep 会抛 OverflowError。
MIN_WATCH_INTERVAL = 0.1
MAX_WATCH_INTERVAL = 86400.0
# 实时循环的休眠入口单独暴露：测试替换它即可验证溢出兜底，不用改全局 time.sleep。
_SLEEP = time.sleep


def _num(value) -> float:
    if isinstance(value, bool):
        raise ValueError("价格不能是布尔值")
    try:
        v = float(value)
    except OverflowError:
        raise ValueError("价格超出可表示范围") from None
    if not math.isfinite(v) or v < 0:
        raise ValueError("价格必须是非负有限数")
    if v > MAX_PRICE_PER_MILLION:
        raise ValueError("价格超出上限")
    return v


def _valid_rates(hit, miss, out) -> bool:
    return 0 < hit <= miss < out


def _clean_entry(entry) -> dict | None:
    """校验并规范化一条价条目；结构不合法返回 None。"""
    if not isinstance(entry, dict):
        return None
    try:
        hit, miss, out = _num(entry["hit"]), _num(entry["miss"]), _num(entry["out"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not _valid_rates(hit, miss, out):
        return None
    vendor = str(entry.get("vendor") or "").lower()
    if vendor not in VENDOR_NAMES:
        return None
    clean = {"vendor": vendor, "hit": hit, "miss": miss, "out": out}
    peak = entry.get("peak")
    if isinstance(peak, dict):
        try:
            ph, pm, po = _num(peak["hit"]), _num(peak["miss"]), _num(peak["out"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
        if _valid_rates(ph, pm, po):
            clean["peak"] = {"hit": ph, "miss": pm, "out": po}
    cw = entry.get("cache_write")
    if isinstance(cw, dict):
        vals = {}
        for key in ("5m", "1h"):
            if key in cw:
                try:
                    vals[key] = _num(cw[key])
                except (TypeError, ValueError, OverflowError):
                    pass
        if vals:
            clean["cache_write"] = vals
    return clean


def price_cache_path() -> Path:
    """在线价表缓存位置；不写 ~/.workbuddy，保持数据目录只读。"""
    override = os.environ.get(PRICE_CACHE_ENV)
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "WorkBuddyTokenCost" / "pricing_cache.json"
    return Path.home() / ".cache" / "WorkBuddyTokenCost" / "pricing_cache.json"


def load_price_book(use_cache: bool = True, cache_path: Path | str | None = None
                    ) -> tuple[dict, str, float]:
    """返回 (价表, 来源说明, 更新时间戳)。内置价表打底，本地缓存按模型覆盖。"""
    book = copy.deepcopy(BUILTIN_PRICE_BOOK)
    if not use_cache:
        return book, f"内置价表（离线 · {len(book)} 个模型）", 0.0
    path = Path(cache_path) if cache_path else price_cache_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return book, f"内置价表（{len(book)} 个模型）", 0.0
    models = data.get("models") if isinstance(data, dict) else None
    updated_at = 0.0
    if isinstance(data, dict):
        raw_ts = data.get("updated_at")
        if isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool):
            try:
                ts_val = float(raw_ts)
            except (TypeError, ValueError, OverflowError):
                ts_val = 0.0
            # 拒绝 NaN/Infinity/负值/远未来时间，避免 fromtimestamp 抛错导致启动失败
            if math.isfinite(ts_val) and 0 < ts_val <= time.time() + 86400:
                updated_at = ts_val
    merged = 0
    if isinstance(models, dict):
        for key, entry in models.items():
            clean = _clean_entry(entry)
            if clean:
                book[str(key).lower()] = clean
                merged += 1
    if merged and updated_at:
        stamp = datetime.fromtimestamp(updated_at, CN_TZ).strftime("%m-%d %H:%M")
        return book, f"本地价表（在线更新于 {stamp} · {len(book)} 个模型）", updated_at
    if merged:
        return book, f"本地价表（更新时间无效 · {len(book)} 个模型）", 0.0
    return book, f"内置价表（{len(book)} 个模型）", 0.0


def _write_price_cache(path: Path, book: dict, updated_at: float, vendors: dict) -> None:
    payload = {"schema": 1, "updated_at": updated_at, "vendors": vendors, "models": book}
    path.parent.mkdir(parents=True, exist_ok=True)
    # 唯一临时名 + 原子替换，避免 GUI/CLI 并发更新互相截断同一 .tmp
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _http_get_text(url: str, timeout: float = 10.0,
                   max_bytes: int = MAX_PRICING_BYTES) -> str:
    """读取官方定价页文本：限制状态码、类型与解压后大小，支持 gzip。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept-Encoding": "gzip",
        "Accept": "text/html,text/plain,text/markdown,*/*;q=0.5",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        if status != 200:
            raise ValueError(f"定价页返回 HTTP {status}")
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype and not (ctype.startswith("text/") or ctype == "application/json"):
            raise ValueError(f"定价页返回了非文本内容: {ctype}")
        enc = (resp.headers.get("Content-Encoding") or "").lower()
        raw = resp.read(max_bytes + 1)
    if "gzip" in enc:
        try:
            # 边解压边限长，避免压缩炸弹在解压后才被大小检查拦截
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                raw = gz.read(max_bytes + 1)
        except (OSError, EOFError, zlib.error) as exc:
            raise ValueError(f"定价页 gzip 解压失败: {exc}") from exc
    if len(raw) > max_bytes:
        raise ValueError(f"定价页超过 {max_bytes // (1024 * 1024)} MiB 上限，已中止解析")
    return raw.decode("utf-8", "replace")


def parse_deepseek_prices(page: str) -> dict:
    """DeepSeek 官方页：deepseek-flash / deepseek-v4-pro 各取峰谷 6 个单价。"""
    m = re.search(
        r"模型</td>\s*<td>([a-z0-9.\-]+)(?:<sup>.*?</sup>)?</td>\s*"
        r"<td>([a-z0-9.\-]+)</td>", page, re.I)
    if not m:
        raise ValueError("DeepSeek 价格表未找到模型列")
    names = [m.group(1).lower(), m.group(2).lower()]
    start = page.find("价格", m.end())
    end = page.find("</table>", start if start >= 0 else m.end())
    seg = page[start:end if end > 0 else (start + 20000)]
    rows = re.findall(
        r"<td>(空闲|高峰)时段</td><td>([\d.]+)元</td><td>([\d.]+)元</td>", seg)
    if len(rows) != 6 or [r[0] for r in rows] != ["空闲", "高峰"] * 3:
        raise ValueError("DeepSeek 价格表结构已变化，未解析到 6 行峰谷价")
    vals = [(_num(r[1]), _num(r[2])) for r in rows]
    entries: dict[str, dict] = {}
    for idx, name in enumerate(names):
        off = {"hit": vals[0][idx], "miss": vals[2][idx], "out": vals[4][idx]}
        peak = {"hit": vals[1][idx], "miss": vals[3][idx], "out": vals[5][idx]}
        if not _valid_rates(off["hit"], off["miss"], off["out"]):
            raise ValueError(f"DeepSeek {name} 闲时价格不合理")
        for key in ("hit", "miss", "out"):
            if abs(off[key] * 2 - peak[key]) > 1e-6:
                raise ValueError(f"DeepSeek {name} 峰谷价不满足 1:2 关系")
        entries[name] = {**off, "peak": peak}
    return entries


def parse_zhipu_prices(page: str) -> dict:
    """智谱 BigModel 官方页：仅取“唯一一行且条件为单值上下文”的 GLM 模型，阶梯/多规格整体丢弃。"""
    rows_by_key: dict[str, list[list[str]]] = {}
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 6:
            continue
        cells = [re.sub(r"<[^>]+>", "", td).strip() for td in tds]
        if not re.fullmatch(r"GLM-[0-9A-Za-z.\-]+", cells[0]):
            continue
        rows_by_key.setdefault(cells[0].lower(), []).append(cells)
    entries: dict[str, dict] = {}
    for key, rows in rows_by_key.items():
        # 同名多行 = 按长度/规格分级；条件列非单值（如“输入长度 ≥32K”）同样视为阶梯
        if len(rows) != 1 or not re.fullmatch(r"\d+(?:\.\d+)?[KMG]", rows[0][1]):
            continue
        cells = rows[0]
        try:
            price_in, price_out, price_hit = _num(cells[2]), _num(cells[3]), _num(cells[5])
        except ValueError:
            continue
        if _valid_rates(price_hit, price_in, price_out):
            entries[key] = {"hit": price_hit, "miss": price_in, "out": price_out}
    if not entries:
        raise ValueError("智谱价格表未解析到 GLM 模型")
    return entries


def parse_kimi_prices(page: str) -> dict:
    """Kimi 官方页：K3 表行依次为 输入、输出、缓存命中、缓存写入 5min、缓存写入 1h。"""
    pattern = re.compile(
        r"children:`([A-Za-z0-9._\-]+)`\}\),"
        r"`¥([\d.]+) / MTok`,`¥([\d.]+) / MTok`,`¥([\d.]+) / MTok`,"
        r"`¥([\d.]+) / MTok`,`¥([\d.]+) / MTok`")
    entries: dict[str, dict] = {}
    for m in pattern.finditer(page):
        name = m.group(1).lower()
        if not name.startswith("kimi-"):
            continue
        miss, out, hit, cw5, cw1 = (_num(m.group(i)) for i in range(2, 7))
        if not _valid_rates(hit, miss, out):
            continue
        entries.setdefault(name, {
            "hit": hit, "miss": miss, "out": out,
            "cache_write": {"5m": cw5, "1h": cw1},
        })
    if not entries:
        raise ValueError("Kimi 价格表未解析到模型")
    return entries


def parse_minimax_prices(md: str) -> dict:
    """MiniMax 官方定价概览 Markdown：只取“官方模型”小节，忽略三方模型表。"""
    parts = md.split("### 官方模型", 1)
    if len(parts) != 2:
        raise ValueError("MiniMax 价格表未找到官方模型小节")
    body = parts[1].split("\n### ", 1)[0]
    entries: dict[str, dict] = {}
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip().strip("*").strip() for c in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        name = cells[0]
        if not re.fullmatch(r"MiniMax-[A-Za-z0-9.\-]+", name):
            continue
        if name.lower() == "minimax-internal-model":
            continue
        try:
            price_in, price_out, price_hit = _num(cells[1]), _num(cells[2]), _num(cells[3])
        except ValueError:
            continue
        if _valid_rates(price_hit, price_in, price_out):
            entries[name.lower()] = {"hit": price_hit, "miss": price_in, "out": price_out}
    if not entries:
        raise ValueError("MiniMax 价格表未解析到官方模型")
    return entries


def parse_tencent_prices(page: str) -> dict:
    """腾讯云 TokenHub 价格页：只取 hy* 自有模型行，忽略同页第三方模型；首个地域表为准。"""
    entries: dict[str, dict] = {}
    for row in page.split("<tr")[1:]:
        vals = re.findall(r'data-slate-string="true">(.*?)</span>', row)
        if len(vals) < 7:
            continue
        cells = [html_lib.unescape(v).strip() for v in vals]
        model_id = cells[1].lower()
        if not model_id.startswith("hy"):
            continue
        try:
            price_in, price_out, price_hit = _num(cells[4]), _num(cells[5]), _num(cells[6])
        except ValueError:
            continue
        if model_id not in entries and _valid_rates(price_hit, price_in, price_out):
            entries[model_id] = {"hit": price_hit, "miss": price_in, "out": price_out}
    if not entries:
        raise ValueError("腾讯混元价格表未解析到 Hy 模型")
    return entries


VENDOR_PARSERS = {
    "deepseek": parse_deepseek_prices,
    "zhipu": parse_zhipu_prices,
    "kimi": parse_kimi_prices,
    "minimax": parse_minimax_prices,
    "tencent": parse_tencent_prices,
}


def fetch_vendor_prices(vendor: str, timeout: float = 10.0) -> dict:
    """拉取并解析单一厂商官方定价页；返回清洗后的 {官方模型名: 价条目}。"""
    _, url = VENDOR_SOURCES[vendor]
    raw = VENDOR_PARSERS[vendor](_http_get_text(url, timeout=timeout))
    entries: dict[str, dict] = {}
    for key, entry in raw.items():
        candidate = dict(entry) if isinstance(entry, dict) else {}
        candidate["vendor"] = vendor
        clean = _clean_entry(candidate)
        if clean is None:
            raise ValueError(f"{vendor} 返回了非法价格条目: {key}")
        entries[str(key).lower()] = clean
    if not entries:
        raise ValueError(f"{vendor} 价格表为空")
    return entries


_CACHE_LOCKS: dict[str, threading.Lock] = {}
_CACHE_LOCKS_GUARD = threading.Lock()


def _thread_cache_lock(path: Path) -> threading.Lock:
    key = str(path.resolve()) if path else str(path)
    with _CACHE_LOCKS_GUARD:
        lock = _CACHE_LOCKS.get(key)
        if lock is None:
            lock = _CACHE_LOCKS[key] = threading.Lock()
        return lock


@contextmanager
def _price_cache_lock(path: Path):
    """串行化多个进程/线程对同一价表缓存的读-改-写，避免成功更新互相覆盖。"""
    thread_lock = _thread_cache_lock(path)
    with thread_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name(path.name + ".lock")
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        locked = False
        try:
            if os.name == "nt":
                import msvcrt
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                deadline = time.monotonic() + 15.0
                while True:
                    try:
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX)
                locked = True
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


def refresh_price_book(current_book: dict, cache_path: Path | str | None = None,
                       timeout: float = 10.0) -> dict:
    """并发拉取 5 家官方定价页；成功厂商整体替换，失败厂商保留原价并写回缓存。"""
    results: dict[str, tuple[bool, dict, str]] = {}
    done_q: queue.Queue = queue.Queue()

    def worker(vendor: str) -> None:
        try:
            done_q.put((vendor, True, fetch_vendor_prices(vendor, timeout)))
        except Exception as exc:
            done_q.put((vendor, False, f"{type(exc).__name__}: {exc}"))

    # 守护线程：超时后不必等待慢速网络请求结束，也不会在 CLI 退出时拖住进程
    for vendor in VENDOR_SOURCES:
        threading.Thread(target=worker, args=(vendor,), daemon=True,
                         name=f"price-fetch-{vendor}").start()
    deadline = time.monotonic() + max(0.0, timeout) + 5.0
    for _ in VENDOR_SOURCES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            vendor, ok, payload = done_q.get(timeout=remaining)
        except queue.Empty:
            break
        if not ok:
            results[vendor] = (False, {}, payload)
            continue
        raw_entries = payload
        try:
            cleaned: dict[str, dict] = {}
            for key, entry in raw_entries.items():
                candidate = dict(entry) if isinstance(entry, dict) else {}
                candidate.setdefault("vendor", vendor)
                clean = _clean_entry(candidate)
                if clean is None:
                    raise ValueError(f"非法价格条目: {key}")
                cleaned[str(key).lower()] = clean
            results[vendor] = (True, cleaned, "")
        except Exception as exc:
            results[vendor] = (False, {}, f"{type(exc).__name__}: {exc}")

    path = Path(cache_path) if cache_path else price_cache_path()
    now = time.time()
    vendor_rows = []
    cache_saved = False
    cache_error = ""
    ok = 0
    book = copy.deepcopy(current_book)

    ok_vendors = [(v, results[v][1]) for v in VENDOR_SOURCES
                  if v in results and results[v][0]]
    if ok_vendors:
        try:
            with _price_cache_lock(path):
                try:
                    existing = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    existing = {}
                old_vendors = existing.get("vendors") if isinstance(existing, dict) else None
                if not isinstance(old_vendors, dict):
                    old_vendors = {}
                cached_book, cached_src, _ = load_price_book(use_cache=True, cache_path=path)
                # 以磁盘上的最新缓存为底（其他实例刚更新的厂商不丢），无有效缓存时用当前内存价表
                base_book = cached_book if "本地价表" in cached_src else copy.deepcopy(current_book)
                vendor_meta = dict(old_vendors)
                for vendor, entries in ok_vendors:
                    ok += 1
                    for key in [k for k, e in base_book.items()
                                if isinstance(e, dict) and e.get("vendor") == vendor]:
                        del base_book[key]
                    base_book.update(entries)
                    vendor_meta[vendor] = {"fetched_at": now, "source": VENDOR_SOURCES[vendor][1]}
                book = base_book
                try:
                    _write_price_cache(path, book, now, vendor_meta)
                    cache_saved = True
                except Exception as exc:
                    cache_error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:
            cache_error = f"{type(exc).__name__}: {exc}"
            ok = sum(1 for v in VENDOR_SOURCES if v in results and results[v][0])
            # 锁不可用时退化为仅合并本次成功厂商到当前价表
            for vendor, entries in ok_vendors:
                for key in [k for k, e in book.items()
                            if isinstance(e, dict) and e.get("vendor") == vendor]:
                    del book[key]
                book.update(entries)
    else:
        book = copy.deepcopy(current_book)

    for vendor, (name, url) in VENDOR_SOURCES.items():
        success, entries, error = results.get(vendor, (False, {}, "TimeoutError: 请求超时"))
        vendor_rows.append({"id": vendor, "name": name, "ok": success,
                            "count": len(entries), "error": error, "url": url})

    return {"ok": ok, "failed": len(VENDOR_SOURCES) - ok, "models": len(book),
            "updated_at": now, "vendors": vendor_rows, "book": book,
            "cache_saved": cache_saved, "cache_error": cache_error}


def refresh_summary_text(res: dict) -> str:
    parts = [f"{v['name']} {'✓' + str(v['count']) if v['ok'] else '✗'}"
             for v in res.get("vendors", [])]
    text = (f"定价更新：{res.get('ok', 0)}/{len(res.get('vendors', []))} 家成功，"
            f"价表 {res.get('models', 0)} 个模型（{'、'.join(parts)}）")
    if res.get("cache_error"):
        text += f"；缓存写入失败: {res['cache_error']}"
    return text


def canonical_model(name: str) -> str:
    key = (name or "").strip().lower()
    return MODEL_ALIASES.get(key, key)


def _is_local_host(host: str) -> bool:
    """回环/私网/单标签主机名/mDNS 名称视为本地部署；除此之外都按自付 API 处理。"""
    h = (host or "").strip().rstrip(".").lower()
    if not h:
        return False
    if (h in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or h.endswith(".local")
            or h.endswith(".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return "." not in h
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified


def load_model_endpoints(root: Path) -> dict[str, dict]:
    """读取 <root>/models.json 的自定义端点，仅取 id/name/vendor/url，不保留 apiKey。

    回环/私网地址视为本地部署（成本 0）；公网地址视为自付 API。
    """
    try:
        data = json.loads((Path(root) / "models.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    if not isinstance(data, list):
        return out
    for item in data:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        host = ""
        try:
            host = (urlparse(str(item.get("url") or "")).hostname or "").lower()
        except ValueError:
            host = ""
        out[mid.lower()] = {
            "id": mid,
            "name": str(item.get("name") or mid),
            "vendor": str(item.get("vendor") or ""),
            "host": host,
            "local": _is_local_host(host),
        }
    return out


def classify_model(model_raw: str, rmid: str, endpoints: dict[str, dict]
                   ) -> tuple[str, str]:
    """返回 (计费类别, 规范模型名)。

    platform：WorkBuddy 平台路由调用；self_api：custom-local 指向公网自付端点；
    local：custom-local 指向回环/私网本地部署（成本 0）。
    """
    rm = (rmid or "").strip()
    if rm.lower().startswith("custom-local:"):
        cid = rm.split(":", 1)[1].strip().lower()
        ep = endpoints.get(cid)
        mode = "local" if (ep and ep.get("local")) else "self_api"
        return mode, canonical_model(cid)
    return "platform", canonical_model(model_raw or rm)


def load_session_meta(db_path: Path) -> tuple[dict, str | None]:
    meta: dict[str, dict] = {}
    note = None
    # as_uri() 只接受绝对路径；--root 允许相对路径，这里先归一化
    db_path = db_path.expanduser().resolve()
    if not db_path.exists():
        return meta, "未找到 workbuddy.db，会话标题改用 jsonl 内的 ai-title 记录"
    con = None
    try:
        con = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=3)
        # 旧库/精简库（如 demo-data、旧版本升级前）没有 user_id 列：退回旧查询，会话归入「未归属账号」
        try:
            cur = con.execute(
                "select id,title,custom_title,model,status,created_at,updated_at,user_id"
                " from sessions"
            )
            has_account = True
        except sqlite3.OperationalError:
            cur = con.execute(
                "select id,title,custom_title,model,status,created_at,updated_at from sessions"
            )
            has_account = False
        for row in cur:
            sid, title, custom, model, status, created, updated = row[:7]
            uid = row[7] if has_account else ""
            meta[sid] = {
                "title": custom or title or "",
                "model": model or "",
                "status": status or "",
                "created": created,
                "updated": updated,
                "account": _plain_label(uid),
            }
    except Exception as exc:
        note = f"读取 workbuddy.db 失败（{type(exc).__name__}: {exc}），标题改用 jsonl"
    finally:
        # 异常路径也要关闭连接，否则 Windows 下 db 文件被占用且句柄泄漏
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return meta, note


def load_active_ids(active_dir: Path) -> set[str]:
    ids: set[str] = set()
    for p in active_dir.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        # 坏文件可能是 null/数组/数字，或 sessionId 非字符串；不能因此拖垮整个启动。
        if not isinstance(d, dict) or d.get("kind") != "interactive":
            continue
        sid = d.get("sessionId")
        if isinstance(sid, str) and sid:
            ids.add(sid)
    return ids


# 可接受的毫秒时间戳范围（2000-01-01 ~ 2100-01-01，北京时间），防止畸形日志触发 fromtimestamp 崩溃
MIN_TS_MS = 946684800000
MAX_TS_MS = 4102444800000


def valid_timestamp_ms(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if MIN_TS_MS <= value < MAX_TS_MS:
        return value
    return None


def _sanitize_text(value: str) -> str:
    """把孤立代理项等不能按 UTF-8 编码的字符替换掉，避免导出/界面编码崩溃。"""
    if not isinstance(value, str):
        return ""
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return value.encode("utf-8", "replace").decode("utf-8")


_DISPLAY_STRIP_RE = re.compile(r"[<>\x00-\x1f\x7f]")


def _plain_label(value) -> str:
    """账号标签会进入 QLabel/tooltip（富文本自动识别）：去掉尖括号与控制字符，避免被当 HTML 解析。"""
    return _DISPLAY_STRIP_RE.sub("", _sanitize_text(str(value or ""))).strip()


def _nonneg_int(value, maximum: int | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if n < 0:
        return None
    if maximum is not None and n > maximum:
        return None
    return n


def parse_record(d: dict):
    """把一条 jsonl 记录规整为用量字典；无用量或字段畸形返回 None。"""
    if not isinstance(d, dict):
        return None
    pd = d.get("providerData")
    if not isinstance(pd, dict):
        pd = {}
    ru = pd.get("rawUsage")
    model = pd.get("model") or ""
    rmid = str(pd.get("requestModelId") or "")
    mid = pd.get("messageId") or d.get("id")
    if isinstance(mid, (dict, list, set)):
        mid = None
    if isinstance(ru, dict) and "prompt_tokens" in ru:
        p = _nonneg_int(ru.get("prompt_tokens"), MAX_TOKENS_PER_REQUEST)
        if p is None:
            return None
        h = _nonneg_int(ru.get("prompt_cache_hit_tokens"))
        h = 0 if h is None else min(h, p)
        m = _nonneg_int(ru.get("prompt_cache_miss_tokens"))
        m = 0 if m is None else min(m, p)
        if h + m != p:
            details = ru.get("prompt_tokens_details")
            if isinstance(details, dict) and details.get("cached_tokens") is not None:
                cached = _nonneg_int(details.get("cached_tokens"))
                if cached is not None:
                    h = min(cached, p)
            m = p - h
        raw_out = ru.get("completion_tokens")
        if raw_out is None:
            o = 0
        else:
            o = _nonneg_int(raw_out, MAX_TOKENS_PER_REQUEST)
            if o is None:
                return None
        quota = ru.get("quota")
        if not model and isinstance(quota, dict):
            model = quota.get("model") or ""
        credit = ru.get("credit")
        credit_val = None
        if isinstance(credit, (int, float)) and not isinstance(credit, bool):
            try:
                cand = float(credit)
            except (TypeError, ValueError, OverflowError):
                cand = None
            # 超上限按「缺 credit」处理：用量仍计入，只不信任这条积分值，避免合计溢出成 inf
            if (cand is not None and math.isfinite(cand)
                    and 0 <= cand <= MAX_CREDIT_PER_RECORD):
                credit_val = cand
        cw_raw = _nonneg_int(ru.get("prompt_cache_write_tokens"),
                             MAX_TOKENS_PER_REQUEST) or 0
        if not cw_raw:
            cw_raw = _nonneg_int(ru.get("cache_creation_input_tokens"),
                                 MAX_TOKENS_PER_REQUEST) or 0
        return {
            "prompt": p, "hit": h, "miss": m, "output": o,
            "model": _sanitize_text(str(model)),
            "message_id": mid,
            "credit": credit_val,
            "request_model_id": rmid,
            "cache_write": cw_raw,
        }
    msg = d.get("message")
    u = msg.get("usage") if isinstance(msg, dict) else None
    if isinstance(u, dict) and "input_tokens" in u:
        p = _nonneg_int(u.get("input_tokens"), MAX_TOKENS_PER_REQUEST)
        if p is None:
            return None
        h = _nonneg_int(u.get("cache_read_input_tokens"))
        h = min(0 if h is None else h, p)
        raw_out = u.get("output_tokens")
        if raw_out is None:
            o = 0
        else:
            o = _nonneg_int(raw_out, MAX_TOKENS_PER_REQUEST)
            if o is None:
                return None
        return {
            "prompt": p, "hit": h, "miss": p - h, "output": o,
            "model": _sanitize_text(str(model)),
            "message_id": mid,
            "credit": None,
            "request_model_id": rmid,
            "cache_write": _nonneg_int(u.get("cache_creation_input_tokens"),
                                       MAX_TOKENS_PER_REQUEST) or 0,
        }
    return None


def is_peak(ts_ms, holidays: set[str]) -> bool:
    """北京时间：工作日 9:00-12:00 / 14:00-18:00 为高峰；周末与指定节假日为闲时。"""
    if not isinstance(ts_ms, int) or isinstance(ts_ms, bool):
        return False
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000, CN_TZ)
    except (OSError, OverflowError, ValueError):
        return False
    if dt.weekday() >= 5 or dt.date().isoformat() in holidays:
        return False
    return (9 <= dt.hour < 12) or (14 <= dt.hour < 18)


_ISO_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def parse_iso_day(text: str) -> date:
    """只认 YYYY-MM-DD：3.11+ 的 fromisoformat 还会接受 20261225、2026-W52-5，与帮助文案不符。

    CLI 与 GUI 的 --since/--until/--holidays 都走这里，保证两个入口接受的日期格式一致。
    """
    if not isinstance(text, str) or not _ISO_DAY_RE.fullmatch(text):
        raise ValueError(text)
    return date.fromisoformat(text)


def parse_date_bounds(since_text: str, until_text: str) -> tuple[date | None, date | None]:
    """解析 --since/--until；格式错误或起止颠倒时抛出带说明的 ValueError。"""
    try:
        since = parse_iso_day(since_text) if since_text else None
    except ValueError:
        raise ValueError("--since 需为 YYYY-MM-DD 格式") from None
    try:
        until = parse_iso_day(until_text) if until_text else None
    except ValueError:
        raise ValueError("--until 需为 YYYY-MM-DD 格式") from None
    if since and until and since > until:
        raise ValueError("--since 不能晚于 --until")
    return since, until


def parse_holidays(text: str) -> set[str]:
    """解析 --holidays；非法日期直接报错，避免静默失效导致峰谷价算错。"""
    out: set[str] = set()
    for raw in (text or "").split(","):
        item = raw.strip()
        if not item:
            continue
        try:
            day = parse_iso_day(item)
        except ValueError:
            raise ValueError(f"--holidays 日期格式错误：{item}（需 YYYY-MM-DD）") from None
        out.add(day.isoformat())
    return out


def hour_window_bounds_text(start_ms, end_ms) -> tuple[str, str]:
    """整点小时窗口的展示文本（YYYY-MM-DD HH:MM）；缺失或非有限值时给出占位。"""
    def fmt(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        try:
            return datetime.fromtimestamp(v / 1000, CN_TZ).strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            return None

    return fmt(start_ms) or "最早", fmt(end_ms) or "最新"


def fmt_credit(stat: dict) -> str:
    """表格里的积分：没有积分记录的会话显示为短横线。"""
    if not stat.get("credit_records"):
        return "—"
    value = f"{stat['credit']:,.1f}"
    return value + "*" if stat.get("no_credit_records") else value


def fmt_num(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def disp_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def pad(s: str, width: int) -> str:
    return s + " " * max(0, width - disp_width(s))


def clip(s: str, width: int) -> str:
    out, w = "", 0
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        if w + cw > width:
            return out + "…" if disp_width(out) + 1 <= width else out
        out += c
        w += cw
    return out


MODE_USAGE_FIELDS = ("requests", "prompt", "hit", "miss", "output", "total",
                     "peak", "offpeak", "credit", "credit_recs", "no_credit")
SCOPED_USAGE_KEYS = tuple(f"{prefix}_{field}" for prefix in ("wb", "api")
                          for field in MODE_USAGE_FIELDS)


def scoped_usage_defaults() -> dict:
    """金额口径切换所需的独立用量桶；与全量桶分开累计，避免自付调用污染积分。"""
    # 只有 wb_credit/api_credit 是金额累计（float）；*_no_credit 等其余字段都是计数。
    return {key: 0.0 if key in ("wb_credit", "api_credit") else 0
            for key in SCOPED_USAGE_KEYS}


def new_stat(sid: str) -> dict:
    st = {
        "sid": sid, "title": "", "status": "", "models": Counter(),
        "all_models": Counter(), "model_tokens": Counter(),
        "requests": 0, "all_requests": 0,
        "prompt": 0, "hit": 0, "miss": 0, "output": 0,
        "total": 0, "all_tokens": 0, "cost": 0.0,
        # 全部调用口径（含未定价/本地）的用量留档；与已计费用量分开，供 GUI「全部调用」口径展示
        "all_prompt": 0, "all_hit": 0, "all_miss": 0, "all_output": 0,
        "all_peak": 0, "all_offpeak": 0,
        "cost_wb": 0.0, "cost_api": 0.0,
        "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
        "credit": 0.0, "credit_records": 0, "no_credit_records": 0,
        "peak_requests": 0, "offpeak_requests": 0,
        "unpriced": Counter(), "unpriced_canon": Counter(), "estimated": Counter(),
        "first_ts": None, "last_ts": None,
        "subagents": 0, "sub_requests": 0, "sub_tokens": 0, "sub_cost": 0.0,
    }
    st.update(scoped_usage_defaults())
    for prefix in ("wb", "api"):
        st[f"{prefix}_models"] = Counter()
        st[f"{prefix}_model_tokens"] = Counter()
    return st


SUMMARY_RE = re.compile(r'summary="([^"]+)"')


def _texts_of(value) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, list):
        for c in value:
            if isinstance(c, dict) and isinstance(c.get("text"), str):
                out.append(c["text"])
            elif isinstance(c, str):
                out.append(c)
    return out


def subagent_label(d: dict) -> str:
    """从子 agent 首条团队消息里取成员名（如 grid / prism）。"""
    texts = _texts_of(d.get("content"))
    msg = d.get("message")
    if isinstance(msg, dict):
        texts += _texts_of(msg.get("content"))
    m = SUMMARY_RE.search("\n".join(texts))
    if not m:
        return ""
    s = m.group(1).strip()
    if " for " in s:
        s = s.rsplit(" for ", 1)[1]
    return s[:24]


@dataclass
class Snapshot:
    rows: list[dict] = field(default_factory=list)
    total: dict = field(default_factory=dict)
    excluded: dict = field(default_factory=dict)
    files: int = 0
    usage_records: int = 0
    read_errors: int = 0
    elapsed: float = 0.0
    scanned_at: float = 0.0
    hit_rate: float = 0.0
    # 按北京日期聚合：日期字符串 -> {requests, prompt, hit, miss, output, total, cost, peak, offpeak}
    daily_total: dict = field(default_factory=dict)
    daily_by_session: dict = field(default_factory=dict)
    # 当天按小时聚合：小时(0-23) -> 同上结构，供"今天"分时柱状图使用；由按日分时留档派生
    today: str = ""
    hourly_total: dict = field(default_factory=dict)
    hourly_by_session: dict = field(default_factory=dict)
    # 任意自然日的分时留档：日期 -> 小时 -> 桶，单日筛选时无需重扫即可画出该日分时图
    hourly_total_by_day: dict = field(default_factory=dict)
    hourly_by_session_day: dict = field(default_factory=dict)
    # 父会话 sid -> 该会话拉起的子 agent 列表（团队成员）
    subagents: dict = field(default_factory=dict)
    # sid -> 子 agent id -> 日期 -> 当日用量，用于按任意日期范围准确聚合子 agent
    sub_daily: dict = field(default_factory=dict)
    # sid -> 子 agent id -> 日期 -> 小时 -> 桶：供 GUI「24 小时」跨日整点窗口准确统计子 agent
    sub_hourly: dict = field(default_factory=dict)
    sub_files: int = 0
    # 含全部模型（未计费/未定价均收录）的按日/按小时留档：sid -> day/hour -> {requests, tokens, models}
    all_daily_by_session: dict = field(default_factory=dict)
    all_hourly_by_session: dict = field(default_factory=dict)
    all_hourly_by_session_day: dict = field(default_factory=dict)
    # 单模型留档（键为规范模型名）：模型视图与「价格变化」直接读取，无需重扫
    model_daily_total: dict = field(default_factory=dict)
    model_daily_by_session: dict = field(default_factory=dict)
    model_hourly_by_day: dict = field(default_factory=dict)
    model_hourly_by_session_day: dict = field(default_factory=dict)
    # 单模型下的子 agent 按日留档：模型 -> sid -> 子 agent 文件 stem -> 日期 -> new_sub_day 桶
    sub_model_daily: dict = field(default_factory=dict)
    # 单模型子 agent 小时留档：模型 -> sid -> 子 agent 文件 stem -> 日期 -> 小时 -> 桶
    sub_model_hourly: dict = field(default_factory=dict)
    # 每日活动边界：日期 -> {first_ts, last_ts, requests, tokens}（全部记录，含未定价/本地），
    # 供「使用报告」计算单日使用跨度、最早/最晚请求、连续使用天数等时间维度统计
    day_bounds: dict = field(default_factory=dict)
    # 使用时长：sid -> 合并后的活跃区间元组 ((start_ms, end_ms), ...)，含该会话主文件与
    # 子 agent 文件的活动事件（<=USAGE_IDLE_GAP_SECONDS 桥接）与工具 call→result 区间并集；
    # 供「使用报告」按所选日期裁剪并做全局墙钟并集
    usage_intervals_by_session: dict = field(default_factory=dict)
    # 使用时长辅助统计（按账号投影过滤）：sid -> 北京日期 -> 活动事件数 / 工具区间数（按 call 开始日归属）
    usage_event_count_by_session_day: dict = field(default_factory=dict)
    usage_tool_span_count_by_session_day: dict = field(default_factory=dict)
    # 事件区间会话的账号归属（含无 token 用量记录但产生事件/工具区间的会话），供账号投影过滤
    usage_account_by_session: dict = field(default_factory=dict)
    # 账号视图：rows 带 account（sessions.user_id，空串=未归属），下面各项按账号投影后重建
    account: str = ""
    day_bounds_by_session: dict = field(default_factory=dict)
    files_by_account: dict = field(default_factory=dict)
    sub_files_by_account: dict = field(default_factory=dict)
    read_errors_by_account: dict = field(default_factory=dict)
    # 本次扫描读取失败（非文件不存在）的 sid：GUI 清理详情窗口时跳过，避免瞬时 IO 错误误关窗口
    read_error_sids: set = field(default_factory=set)
    # 细粒度时间窗口（24 小时分时子窗口）：非 0 时各「小时」留档的键是相对 slot_origin_ms 的
    # 槽位序号（ts - origin // slot_bucket_ms），而不是 0–23 的整点小时；窗口外的记录已在采集前剔除
    window_start_ms: int = 0
    window_end_ms: int = 0
    slot_origin_ms: int = 0
    slot_bucket_ms: int = 0


@dataclass
class Context:
    args: object
    root: Path
    price_book: dict
    price_source: str
    price_time: float
    meta: dict
    meta_note: str | None
    active_ids: set[str]
    excluded_active: set[str]
    since: date | None
    until: date | None
    holidays: set[str]
    endpoints: dict = field(default_factory=dict)
    # 整点小时窗口（毫秒，左闭右开）：GUI「24 小时」导出时与界面窗口逐条对齐；None=不限制
    hour_start_ms: int | None = None
    hour_end_ms: int | None = None
    # 细粒度槽位归档（24 小时分时子窗口）：必须与 hour_start_ms/hour_end_ms 同时设置
    slot_bucket_ms: int | None = None
    slot_origin_ms: int | None = None


def window24_bounds_ms(now: datetime | None = None) -> tuple[int, int, int]:
    """近 24 小时分时窗口边界 (start_ms, end_ms, bucket_ms)：整分钟对齐、左闭右开。

    窗口为 [end - 24h, end)，end 取调用时刻所在整分钟；288 个 5 分钟桶恰好铺满 24 小时。
    """
    anchor = (now or datetime.now(CN_TZ)).replace(second=0, microsecond=0)
    end = int(anchor.timestamp() * 1000)
    return end - WINDOW24_SPAN_MS, end, WINDOW24_BUCKET_MS


# 账号投影：rows 的 account 来自 sessions.user_id；空串表示无账号标识（旧库/未归属）
UNASSIGNED_ACCOUNT = "__unassigned__"

_TOTAL_NUM_KEYS = ("requests", "prompt", "hit", "miss", "output", "total",
                   "cost", "peak_requests", "offpeak_requests",
                   "all_requests", "all_tokens", "all_prompt", "all_hit",
                   "all_miss", "all_output", "all_peak", "all_offpeak",
                   "subagents", "sub_requests", "sub_tokens", "sub_cost",
                   "credit", "credit_records", "no_credit_records",
                   "cost_wb", "cost_api", "tokens_wb", "tokens_api", "tokens_local")


def _merge_buckets(dst: dict, src: dict) -> None:
    """把桶 src 逐字段累加进 dst：数值相加，嵌套计数（Counter 与 {键: [次数, tokens]}）按键合并。"""
    for key, val in src.items():
        if isinstance(val, dict):
            slot = dst.get(key)
            if not isinstance(slot, dict):
                slot = dst[key] = {}
            _merge_buckets(slot, val)
        elif (isinstance(val, (list, tuple)) and len(val) == 2
              and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in val)):
            cur = dst.get(key)
            if isinstance(cur, list) and len(cur) == 2:
                cur[0] += val[0]
                cur[1] += val[1]
            else:
                dst[key] = [val[0], val[1]]
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            cur = dst.get(key)
            dst[key] = (cur + val if isinstance(cur, (int, float))
                        and not isinstance(cur, bool) else val)


def _sum_days(per_sid_days: dict) -> dict:
    out: dict = {}
    for days in (per_sid_days or {}).values():
        for day, bucket in (days or {}).items():
            _merge_buckets(out.setdefault(day, {}), bucket)
    return out


def _sum_day_hours(per_sid_days: dict) -> dict:
    out: dict = {}
    for days in (per_sid_days or {}).values():
        for day, hours in (days or {}).items():
            slot = out.setdefault(day, {})
            for hour, bucket in (hours or {}).items():
                _merge_buckets(slot.setdefault(hour, {}), bucket)
    return out


def _accumulate_total(total: dict, row: dict) -> None:
    for k in _TOTAL_NUM_KEYS:
        total[k] += row.get(k, 0)
    for k in SCOPED_USAGE_KEYS:
        total[k] += row.get(k, 0)
    for prefix in ("wb", "api"):
        total[f"{prefix}_models"].update(row.get(f"{prefix}_models") or {})
        total[f"{prefix}_model_tokens"].update(row.get(f"{prefix}_model_tokens") or {})
    for k in ("models", "all_models", "model_tokens", "unpriced", "unpriced_canon", "estimated"):
        total[k].update(row.get(k) or {})


def _clone_tree(obj):
    """深拷贝桶/行结构（保留 Counter 类型）；投影结果不得与全账号快照共享可变对象。"""
    if isinstance(obj, Counter):
        return Counter({k: _clone_tree(v) for k, v in obj.items()})
    if isinstance(obj, dict):
        return {k: _clone_tree(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clone_tree(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_clone_tree(v) for v in obj)
    return obj


def project_account_snapshot(snap: "Snapshot", account: str) -> "Snapshot":
    """按账号投影快照：只保留该账号的会话及其日/时/模型/子 agent 汇总。

    空串或 "*" 表示全部账号，直接返回原快照（同一对象）。投影结果深拷贝自全账号快照，
    界面各窗口的局部修改不会反向污染 full_snap，保证切换账号后数据同源一致。
    """
    account = str(account or "").strip()
    if snap is None or account in ("", "*"):
        return snap
    target = "" if account == UNASSIGNED_ACCOUNT else account
    rows = [_clone_tree(r) for r in snap.rows if str(r.get("account") or "") == target]
    sids = {r["sid"] for r in rows}

    def only_sids(mapping):
        if not isinstance(mapping, dict):
            return {}
        return {sid: _clone_tree(v) for sid, v in mapping.items() if sid in sids}

    daily_by_session = only_sids(snap.daily_by_session)
    all_daily_by_session = only_sids(snap.all_daily_by_session)
    hourly_by_session_day = only_sids(snap.hourly_by_session_day)
    all_hourly_by_session_day = only_sids(snap.all_hourly_by_session_day)
    usage_intervals_by_session = only_sids(
        getattr(snap, "usage_intervals_by_session", None))
    usage_event_count_by_session_day = only_sids(
        getattr(snap, "usage_event_count_by_session_day", None))
    usage_tool_span_count_by_session_day = only_sids(
        getattr(snap, "usage_tool_span_count_by_session_day", None))
    # 使用时长还包含无 token 用量记录但产生事件/工具区间的会话：按账号归属一并保留
    usage_acct = getattr(snap, "usage_account_by_session", None)
    if not isinstance(usage_acct, dict):
        usage_acct = {}
    usage_sids = set(sids) | {
        sid for sid, acct in usage_acct.items() if str(acct or "") == target}
    if usage_sids - sids:
        def _only_usage(mapping):
            if not isinstance(mapping, dict):
                return {}
            return {sid: _clone_tree(v) for sid, v in mapping.items()
                    if sid in usage_sids}
        usage_intervals_by_session = _only_usage(
            getattr(snap, "usage_intervals_by_session", None))
        usage_event_count_by_session_day = _only_usage(
            getattr(snap, "usage_event_count_by_session_day", None))
        usage_tool_span_count_by_session_day = _only_usage(
            getattr(snap, "usage_tool_span_count_by_session_day", None))
    usage_account_by_session = {
        sid: _clone_tree(acct) for sid, acct in usage_acct.items() if sid in usage_sids}
    sub_daily = only_sids(snap.sub_daily)
    sub_hourly = only_sids(snap.sub_hourly)
    subagents = only_sids(snap.subagents)
    model_daily_by_session = {}
    for model, per in (snap.model_daily_by_session or {}).items():
        narrowed = only_sids(per)
        if narrowed:
            model_daily_by_session[model] = narrowed
    model_hourly_by_session_day = {}
    for model, per in (snap.model_hourly_by_session_day or {}).items():
        narrowed = only_sids(per)
        if narrowed:
            model_hourly_by_session_day[model] = narrowed
    sub_model_daily = {}
    for model, per in (snap.sub_model_daily or {}).items():
        narrowed = only_sids(per)
        if narrowed:
            sub_model_daily[model] = narrowed
    sub_model_hourly = {}
    for model, per in (snap.sub_model_hourly or {}).items():
        narrowed = only_sids(per)
        if narrowed:
            sub_model_hourly[model] = narrowed

    daily_total = _sum_days(daily_by_session)
    hourly_total_by_day = _sum_day_hours(hourly_by_session_day)
    model_daily_total = {}
    for model, per in model_daily_by_session.items():
        days = _sum_days(per)
        if days:
            model_daily_total[model] = days
    model_hourly_by_day = {}
    for model, per in model_hourly_by_session_day.items():
        hours = _sum_day_hours(per)
        if hours:
            model_hourly_by_day[model] = hours

    day_bounds: dict = {}
    bounds_by_sid = getattr(snap, "day_bounds_by_session", None) or {}
    for sid in sids:
        for day, b in (bounds_by_sid.get(sid) or {}).items():
            db = day_bounds.get(day)
            fts, lts = b.get("first_ts"), b.get("last_ts")
            if db is None:
                day_bounds[day] = {
                    "first_ts": fts, "last_ts": lts,
                    "requests": int(b.get("requests") or 0),
                    "tokens": int(b.get("tokens") or 0),
                }
            else:
                if isinstance(fts, int) and (
                        not isinstance(db["first_ts"], int) or fts < db["first_ts"]):
                    db["first_ts"] = fts
                if isinstance(lts, int) and (
                        not isinstance(db["last_ts"], int) or lts > db["last_ts"]):
                    db["last_ts"] = lts
                db["requests"] += int(b.get("requests") or 0)
                db["tokens"] += int(b.get("tokens") or 0)

    total = new_stat("TOTAL")
    for row in rows:
        _accumulate_total(total, row)
    hit_rate = 100 * total["hit"] / total["prompt"] if total["prompt"] else 0.0
    today = snap.today
    hourly_total = hourly_total_by_day.get(today, {})
    hourly_by_session = {sid: days[today]
                         for sid, days in hourly_by_session_day.items() if today in days}
    all_hourly_by_session = {sid: days[today]
                             for sid, days in all_hourly_by_session_day.items()
                             if today in days}
    files = int((snap.files_by_account or {}).get(target, len(rows)))
    sub_files = int((snap.sub_files_by_account or {}).get(target, 0))
    read_errors = int((snap.read_errors_by_account or {}).get(target, 0))
    usage_records = sum(int(r.get("all_requests") or 0) for r in rows)
    return Snapshot(
        rows=rows, total=total, excluded=only_sids(snap.excluded),
        files=files, usage_records=usage_records, read_errors=read_errors,
        elapsed=snap.elapsed, scanned_at=snap.scanned_at, hit_rate=hit_rate,
        daily_total=daily_total, daily_by_session=daily_by_session,
        today=today, hourly_total=hourly_total, hourly_by_session=hourly_by_session,
        hourly_total_by_day=hourly_total_by_day,
        hourly_by_session_day=hourly_by_session_day,
        subagents=subagents, sub_daily=sub_daily, sub_hourly=sub_hourly, sub_files=sub_files,
        all_daily_by_session=all_daily_by_session,
        all_hourly_by_session=all_hourly_by_session,
        all_hourly_by_session_day=all_hourly_by_session_day,
        model_daily_total=model_daily_total,
        model_daily_by_session=model_daily_by_session,
        model_hourly_by_day=model_hourly_by_day,
        model_hourly_by_session_day=model_hourly_by_session_day,
        sub_model_daily=sub_model_daily, sub_model_hourly=sub_model_hourly, day_bounds=day_bounds,
        usage_intervals_by_session=usage_intervals_by_session,
        account=account,
        day_bounds_by_session={sid: _clone_tree(bounds_by_sid[sid])
                               for sid in sids if sid in bounds_by_sid},
        usage_event_count_by_session_day=usage_event_count_by_session_day,
        usage_tool_span_count_by_session_day=usage_tool_span_count_by_session_day,
        usage_account_by_session=usage_account_by_session,
        files_by_account={target: files},
        sub_files_by_account={target: sub_files},
        read_errors_by_account={target: read_errors},
        read_error_sids=set(snap.read_error_sids or ()),
        window_start_ms=int(getattr(snap, "window_start_ms", 0) or 0),
        window_end_ms=int(getattr(snap, "window_end_ms", 0) or 0),
        slot_origin_ms=int(getattr(snap, "slot_origin_ms", 0) or 0),
        slot_bucket_ms=int(getattr(snap, "slot_bucket_ms", 0) or 0),
    )


def load_account_labels(root: Path) -> dict[str, dict]:
    """读取本地账号快照（storage/skeleton/account-snapshot.json）中当前登录账号的展示信息。"""
    path = Path(root) / "storage" / "skeleton" / "account-snapshot.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    primary = data.get("primary") if isinstance(data, dict) else None
    if not isinstance(primary, dict):
        return {}
    uid = primary.get("uid")
    if not isinstance(uid, str) or not uid:
        return {}
    info: dict = {}
    nickname = _plain_label(primary.get("nickname"))
    if nickname:
        info["nickname"] = nickname
    edition = _plain_label(primary.get("editionType"))
    if edition:
        info["edition"] = edition
    info["is_pro"] = bool(primary.get("isPro"))
    return {_plain_label(uid): info}


def resolve_account_arg(meta: dict, raw: str) -> tuple[str, str | None]:
    """把 --account 解析为 (账号标识, 错误信息)；空/all/* 表示全部账号。"""
    raw = str(raw or "").strip()
    if raw in ("", "*", "all", "ALL", "All"):
        return "", None
    ids = sorted({str(v.get("account") or "") for v in (meta or {}).values()} - {""})
    if raw == UNASSIGNED_ACCOUNT:
        return UNASSIGNED_ACCOUNT, None
    if raw in ids:
        return raw, None
    hits = [uid for uid in ids if uid.startswith(raw)]
    if len(hits) == 1:
        return hits[0], None
    if len(hits) > 1:
        return "", f"--account 前缀不唯一：{raw}（匹配 {len(hits)} 个账号）"
    return "", f"未找到账号：{raw}（本地有账号标识的账号 {len(ids)} 个；--account all 查看全部）"


def new_daily() -> dict:
    """按日期/小时聚合的桶。cost=全部已定价调用；cost_wb=平台；cost_api=自付 API。

    requests/prompt/.../peak/offpeak 只含已计价记录（费用同源）；all_* 含全部记录（含未定价/本地），
    供「全部调用」口径如实统计请求数、Token 与命中率。
    """
    bucket = {"requests": 0, "prompt": 0, "hit": 0, "miss": 0, "output": 0,
              "total": 0, "cost": 0.0, "cost_wb": 0.0, "cost_api": 0.0,
              "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
              "peak": 0, "offpeak": 0,
              "credit": 0.0, "credit_recs": 0, "no_credit": 0,
              "all_requests": 0, "all_tokens": 0,
              "all_prompt": 0, "all_hit": 0, "all_miss": 0, "all_output": 0,
              "all_peak": 0, "all_offpeak": 0}
    bucket.update(scoped_usage_defaults())
    return bucket


def new_model_bucket() -> dict:
    """单模型日/小时桶。

    计费字段（requests/prompt/.../cost_*/peak/offpeak）只含已定价（或估算）记录，
    与 daily_total 口径一致、可逐字段求和还原；all_* 字段含该模型全部记录（含未定价），
    供模型视图展示真实用量（未定价模型只统计不折算）。
    """
    bucket = new_daily()
    bucket.update({"all_requests": 0, "all_tokens": 0, "estimated": 0,
                   "all_prompt": 0, "all_hit": 0, "all_miss": 0,
                   "all_output": 0, "all_peak": 0, "all_offpeak": 0})
    # 模型明细映射只挂在模型桶上，普通日桶保持纯数值以便跨模型逐字段求和。
    for prefix in ("wb", "api"):
        bucket[f"{prefix}_models"] = Counter()
        bucket[f"{prefix}_model_tokens"] = Counter()
    return bucket


def credit_value_per_100(bucket: dict) -> float | None:
    """每 100 积分的平台折算金额（元）：cost_wb / credit * 100。

    无积分（如自付端点）或无平台折算金额（未定价模型 cost_wb 为 0）或非有限值时返回 None，
    不把「没有价格」当成 0 元。
    """
    try:
        credit = float(bucket.get("credit") or 0.0)
        cost_wb = float(bucket.get("cost_wb") or 0.0)
        if (not (math.isfinite(credit) and math.isfinite(cost_wb))
                or credit <= 0 or cost_wb <= 0):
            return None
        value = cost_wb / credit * 100.0
    except (TypeError, ValueError, OverflowError):
        return None
    # 次正规数等极小分母会让除法溢出成 inf，不能当成有效折算值
    return value if math.isfinite(value) else None


def new_sub_day() -> dict:
    """子 agent 的单日桶：同时保留计费口径与全部模型/积分留档。"""
    bucket = {"requests": 0, "all_requests": 0, "total": 0, "all_tokens": 0,
              "all_prompt": 0, "all_hit": 0, "all_miss": 0, "all_output": 0,
              "all_peak": 0, "all_offpeak": 0,
              "cost": 0.0, "cost_wb": 0.0, "cost_api": 0.0,
              "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
              "peak": 0, "offpeak": 0,
              "credit": 0.0, "credit_recs": 0, "no_credit": 0,
              "models": {}, "all_models": {}, "model_tokens": {}}
    bucket.update(scoped_usage_defaults())
    for prefix in ("wb", "api"):
        bucket[f"{prefix}_models"] = {}
        bucket[f"{prefix}_model_tokens"] = {}
    return bucket


def bucket_add(bucket: dict, rec: tuple, cost: float, peak: bool,
               cost_wb: float | None = None, cost_api: float = 0.0,
               *, mode: str | None = None, credit=None,
               model_raw: str | None = None) -> None:
    bucket["requests"] += 1
    bucket["prompt"] += rec[1]
    bucket["hit"] += rec[2]
    bucket["miss"] += rec[3]
    bucket["output"] += rec[4]
    bucket["total"] += rec[1] + rec[4]
    bucket["cost"] += cost
    bucket["cost_wb"] += cost if cost_wb is None else cost_wb
    bucket["cost_api"] += cost_api
    if peak:
        bucket["peak"] += 1
    else:
        bucket["offpeak"] += 1
    prefix = {"platform": "wb", "self_api": "api"}.get(mode or "")
    if prefix:
        bucket[f"{prefix}_requests"] += 1
        bucket[f"{prefix}_prompt"] += rec[1]
        bucket[f"{prefix}_hit"] += rec[2]
        bucket[f"{prefix}_miss"] += rec[3]
        bucket[f"{prefix}_output"] += rec[4]
        bucket[f"{prefix}_total"] += rec[1] + rec[4]
        bucket[f"{prefix}_peak" if peak else f"{prefix}_offpeak"] += 1
        if model_raw is not None:
            counts = bucket.get(f"{prefix}_models")
            toks = bucket.get(f"{prefix}_model_tokens")
            if counts is not None:
                counts[model_raw] += 1
            if toks is not None:
                toks[model_raw] += rec[1] + rec[4]
        if prefix == "wb":
            if credit is None:
                bucket["wb_no_credit"] += 1
            else:
                bucket["wb_credit"] += credit
                bucket["wb_credit_recs"] += 1


def scoped_add(bucket: dict, rec: tuple, peak: bool, mode: str, credit,
               model_raw: str) -> None:
    """只累计平台/自付口径字段，供不计费的未定价模型补齐模型视图与子 agent 口径。"""
    prefix = {"platform": "wb", "self_api": "api"}.get(mode)
    if not prefix:
        return
    _, p_tok, hit, miss, out_tok, *_ = rec
    tokens = p_tok + out_tok
    bucket[f"{prefix}_requests"] += 1
    bucket[f"{prefix}_prompt"] += p_tok
    bucket[f"{prefix}_hit"] += hit
    bucket[f"{prefix}_miss"] += miss
    bucket[f"{prefix}_output"] += out_tok
    bucket[f"{prefix}_total"] += tokens
    bucket[f"{prefix}_peak" if peak else f"{prefix}_offpeak"] += 1
    counts = bucket.get(f"{prefix}_models")
    toks = bucket.get(f"{prefix}_model_tokens")
    if counts is not None:
        counts[model_raw] = counts.get(model_raw, 0) + 1
    if toks is not None:
        toks[model_raw] = toks.get(model_raw, 0) + tokens
    if prefix == "wb":
        if credit is None:
            bucket["wb_no_credit"] += 1
        else:
            bucket["wb_credit"] += credit
            bucket["wb_credit_recs"] += 1


@dataclass
class FileScan:
    """单个 jsonl 的解析结果缓存。

    子 agent 的 transcript 让数据量翻倍，每 3 秒全量重解析会把界面拖死；
    这里按 (mtime_ns, size) 做文件级缓存，只重读有变化的文件，
    再在内存里做计费聚合（几千条记录，毫秒级）。

    使用总时长事件与工具区间随同一次读行收集：activity_times 为本文件带有效时间戳的
    活动事件毫秒时间戳（去重排序），tool_spans 为同文件内按 callId 配对的
    (function_call_ts, function_call_result_ts) 元组（按开始时间排序）。
    """
    sig: tuple
    records: list
    title: str
    label: str
    activity_times: tuple = ()
    tool_spans: tuple = ()


# 使用总时长：不计入活动事件的元数据记录类型（其余带有效时间戳的记录都算活动事件）
_USAGE_METADATA_TYPES = frozenset(("session-meta", "file-history-snapshot", "ai-title"))


def _merge_usage_intervals(activity_times, tool_spans) -> tuple:
    """同一会话（主文件 + 子 agent 文件）的活动事件与工具区间合并为活跃区间元组。

    口径：活动事件时间点排序后，相邻间隔 <= USAGE_IDLE_GAP_SECONDS 连成 [首事件, 末事件]；
    再与工具 [call_ts, result_ts] 区间一起取并集（重叠或相邻即合并）。
    """
    times = sorted(set(activity_times)) if activity_times else []
    gap_ms = USAGE_IDLE_GAP_SECONDS * 1000
    spans: list[tuple[int, int]] = []
    if times:
        start = prev = times[0]
        for t in times[1:]:
            if t - prev <= gap_ms:
                prev = t
            else:
                spans.append((start, prev))
                start = prev = t
        spans.append((start, prev))
    for s, e in tool_spans or ():
        spans.append((s, e))
    if not spans:
        return ()
    spans.sort(key=lambda x: (x[0], x[1]))
    merged: list[tuple[int, int]] = []
    cur_s, cur_e = spans[0]
    for s, e in spans[1:]:
        if s <= cur_e:
            if e > cur_e:
                cur_e = e
        else:
            merged.append((cur_s, cur_e))
            cur_s, cur_e = s, e
    merged.append((cur_s, cur_e))
    return tuple(merged)


def _usage_day_counts(activity_times, tool_spans) -> tuple[dict, dict]:
    """按北京时间自然日统计活动事件数与工具区间数（工具区间按 call 开始日归属）。

    北京时间固定 UTC+8 无夏令时，用整数日序号换算日期，避免逐条 fromtimestamp 开销。
    """
    ev: dict[str, int] = {}
    sp: dict[str, int] = {}
    day_ms = 86_400_000
    offset = 8 * 3_600_000
    day_labels: dict[int, str] = {}

    def day_of(ts: int) -> str:
        idx = (ts + offset) // day_ms
        label = day_labels.get(idx)
        if label is None:
            label = (date(1970, 1, 1) + timedelta(days=idx)).isoformat()
            day_labels[idx] = label
        return label

    for ts in activity_times or ():
        key = day_of(ts)
        ev[key] = ev.get(key, 0) + 1
    for s, _e in tool_spans or ():
        key = day_of(s)
        sp[key] = sp.get(key, 0) + 1
    return ev, sp


_FILE_CACHE: dict[str, FileScan] = {}
# 同一会话（主文件 + 子 agent 文件）的事件合并结果缓存：未变化文件的会话零重算
_USAGE_MERGE_CACHE: dict[str, tuple] = {}
# 扫描线程与 GUI 导出线程会并发调用 collect()，缓存字典的读写与清理必须串行
_FILE_CACHE_LOCK = threading.RLock()


def _file_cache_key(path: Path, capture_label: bool = False) -> str:
    return f"{path}|label" if capture_label else str(path)


def read_file_cached(path: Path, capture_label: bool = False) -> FileScan:
    try:
        st = path.stat()
    except OSError:
        return FileScan(("missing",), [], "", "")
    key = _file_cache_key(path, capture_label)
    sig = (st.st_mtime_ns, st.st_size)
    with _FILE_CACHE_LOCK:
        cached = _FILE_CACHE.get(key)
    if cached and cached.sig == sig:
        return cached
    records: list[tuple] = []
    title = ""
    label = ""
    activity: list[int] = []
    pending_calls: dict[str, int] = {}
    tool_spans: list[tuple[int, int]] = []
    try:
        fh = path.open(encoding="utf-8", errors="replace")
    except OSError:
        fs = FileScan(("error",), [], "", "")
        with _FILE_CACHE_LOCK:
            _FILE_CACHE[key] = fs
        return fs
    with fh:
        for line in fh:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            if capture_label and not label and d.get("role") == "user":
                label = _sanitize_text(subagent_label(d))
            rec_type = d.get("type")
            if not title and rec_type == "ai-title":
                t = d.get("content") or d.get("title") or ""
                if isinstance(t, str) and t.strip():
                    title = _sanitize_text(t.strip())
            # 使用总时长：同一遍读行同时收集活动事件与工具执行区间（不增加额外磁盘扫描）
            ts = valid_timestamp_ms(d.get("timestamp"))
            if ts is not None and rec_type not in _USAGE_METADATA_TYPES:
                activity.append(ts)
                if rec_type == "function_call":
                    cid = d.get("callId")
                    if isinstance(cid, str) and cid:
                        pending_calls.setdefault(cid, ts)
                elif rec_type == "function_call_result":
                    cid = d.get("callId")
                    if isinstance(cid, str) and cid:
                        call_ts = pending_calls.pop(cid, None)
                        if call_ts is not None and ts >= call_ts:
                            tool_spans.append((call_ts, ts))
            try:
                rec = parse_record(d)
            except Exception:
                rec = None
            if rec is None:
                continue
            records.append((rec["model"] or "unknown", rec["prompt"], rec["hit"],
                            rec["miss"], rec["output"],
                            valid_timestamp_ms(d.get("timestamp")),
                            rec["message_id"], rec["credit"],
                            rec["request_model_id"], rec["cache_write"]))
    fs = FileScan(sig, records, title, label,
                  tuple(sorted(set(activity))),
                  tuple(sorted(tool_spans)))
    with _FILE_CACHE_LOCK:
        _FILE_CACHE[key] = fs
    return fs


def collect(ctx: Context) -> Snapshot:
    """扫描全部会话（含子 agent）并返回全账号快照；可反复调用。

    collect 始终返回全账号快照（不受 ctx.args.account 影响），账号视图由入口在采集后
    调用 project_account_snapshot() 投影，便于 GUI 复用同一份全量快照即时切换账号。
    """
    args = ctx.args
    started = time.perf_counter()
    stats: dict[str, dict] = {}
    excluded: dict[str, dict] = {}
    subagents: dict[str, list] = {}
    files = sorted((ctx.root / "projects").glob("*/*.jsonl"))
    sub_map: dict[str, list[Path]] = {}
    for _p in files:
        _subs = sorted((_p.parent / _p.stem / "subagents").glob("*.jsonl"))
        if _subs:
            sub_map[_p.stem] = _subs
    read_errors = 0
    usage_records = 0
    sub_files = sum(len(v) for v in sub_map.values())
    # 按账号统计文件/子 agent/读取错误数，供投影快照状态栏如实显示（未归属账号键为 ""）
    def _account_of(sid: str) -> str:
        return str((ctx.meta.get(sid) or {}).get("account") or "")

    files_by_account: dict[str, int] = {}
    for _p in files:
        _acct = _account_of(_p.stem)
        files_by_account[_acct] = files_by_account.get(_acct, 0) + 1
    sub_files_by_account: dict[str, int] = {}
    for _sid, _subs in sub_map.items():
        _acct = _account_of(_sid)
        sub_files_by_account[_acct] = sub_files_by_account.get(_acct, 0) + len(_subs)
    read_errors_by_account: dict[str, int] = {}
    read_error_sids: set[str] = set()
    daily_total: dict[str, dict] = {}
    daily_by_session: dict[str, dict] = {}
    hourly_by_day: dict[str, dict[int, dict]] = {}
    hourly_by_session_day: dict[str, dict[str, dict[int, dict]]] = {}
    all_daily: dict[str, dict] = {}
    all_hourly_by_session_day: dict[str, dict[str, dict[int, dict]]] = {}
    sub_daily: dict[str, dict] = {}
    sub_hourly: dict[str, dict] = {}
    model_daily: dict[str, dict[str, dict]] = {}
    model_daily_by_session: dict[str, dict[str, dict[str, dict]]] = {}
    model_hourly_by_day: dict[str, dict[str, dict[int, dict]]] = {}
    model_hourly_by_session_day: dict[str, dict[str, dict[str, dict[int, dict]]]] = {}
    sub_model_daily: dict[str, dict[str, dict[str, dict]]] = {}
    sub_model_hourly: dict[str, dict[str, dict[str, dict]]] = {}
    day_bounds: dict[str, dict] = {}
    day_bounds_by_session: dict[str, dict[str, dict]] = {}
    usage_intervals_by_session: dict[str, tuple] = {}
    usage_event_count_by_session_day: dict[str, dict[str, int]] = {}
    usage_tool_span_count_by_session_day: dict[str, dict[str, int]] = {}
    usage_account_by_session: dict[str, str] = {}
    today = datetime.now(CN_TZ).date().isoformat()
    scanned: set[str] = set()
    # 一次 collect 内绑定同一份价表/端点，避免扫描中途 GUI 换价表造成半旧半新
    book = ctx.price_book
    endpoints = ctx.endpoints
    model_filter = canonical_model(str(getattr(args, "model_filter", "") or ""))
    slot_ms = ctx.slot_bucket_ms
    slot_origin = ctx.slot_origin_ms
    fine = (isinstance(slot_ms, int) and not isinstance(slot_ms, bool) and slot_ms > 0
            and isinstance(slot_origin, int) and not isinstance(slot_origin, bool))
    if fine and (ctx.hour_start_ms is None or ctx.hour_end_ms is None):
        raise ValueError("slot_bucket_ms 需要同时提供 hour_start_ms / hour_end_ms 窗口边界")

    def hour_slot(day_map: dict, key: str, hour: int, factory) -> dict:
        slots = day_map.get(key)
        if slots is None:
            slots = day_map[key] = {}
        bucket = slots.get(hour)
        if bucket is None:
            bucket = slots[hour] = factory()
        return bucket

    def sub_add_all(sd: dict, model_raw: str, p_tok: int, hit: int, miss: int,
                    out_tok: int, tokens: int, tok_key: str, credit,
                    platform: bool, peak: bool) -> None:
        sd["all_requests"] += 1
        sd["all_tokens"] += tokens
        sd["all_prompt"] += p_tok
        sd["all_hit"] += hit
        sd["all_miss"] += miss
        sd["all_output"] += out_tok
        sd["all_peak" if peak else "all_offpeak"] += 1
        sd["all_models"][model_raw] = sd["all_models"].get(model_raw, 0) + 1
        sd["model_tokens"][model_raw] = sd["model_tokens"].get(model_raw, 0) + tokens
        sd[tok_key] += tokens
        if credit is None:
            if platform:
                sd["no_credit"] += 1
        elif platform:
            sd["credit"] += credit
            sd["credit_recs"] += 1

    def stat_add_scoped(st: dict, prefix: str, model_raw: str, p_tok: int,
                        hit: int, miss: int, out_tok: int, tokens: int,
                        peak: bool, credit) -> None:
        st[f"{prefix}_requests"] += 1
        st[f"{prefix}_prompt"] += p_tok
        st[f"{prefix}_hit"] += hit
        st[f"{prefix}_miss"] += miss
        st[f"{prefix}_output"] += out_tok
        st[f"{prefix}_total"] += tokens
        st[f"{prefix}_peak" if peak else f"{prefix}_offpeak"] += 1
        st[f"{prefix}_models"][model_raw] += 1
        st[f"{prefix}_model_tokens"][model_raw] += tokens
        if prefix == "wb":
            if credit is None:
                st["wb_no_credit"] += 1
            else:
                st["wb_credit"] += credit
                st["wb_credit_recs"] += 1

    def sub_add_priced(sd: dict, model_raw: str, p_tok: int, hit: int,
                       miss: int, out_tok: int, tokens: int, cost: float,
                       cost_wb: float, cost_api: float, peak: bool,
                       mode: str, credit) -> None:
        sd["requests"] += 1
        sd["models"][model_raw] = sd["models"].get(model_raw, 0) + 1
        sd["total"] += tokens
        sd["cost"] += cost
        sd["cost_wb"] += cost_wb
        sd["cost_api"] += cost_api
        sd["peak" if peak else "offpeak"] += 1
        prefix = {"platform": "wb", "self_api": "api"}.get(mode)
        if prefix:
            sd[f"{prefix}_requests"] += 1
            sd[f"{prefix}_prompt"] += p_tok
            sd[f"{prefix}_hit"] += hit
            sd[f"{prefix}_miss"] += miss
            sd[f"{prefix}_output"] += out_tok
            sd[f"{prefix}_total"] += tokens
            sd[f"{prefix}_peak" if peak else f"{prefix}_offpeak"] += 1
            counts = sd[f"{prefix}_models"]
            counts[model_raw] = counts.get(model_raw, 0) + 1
            toks = sd[f"{prefix}_model_tokens"]
            toks[model_raw] = toks.get(model_raw, 0) + tokens
            if prefix == "wb":
                if credit is None:
                    sd["wb_no_credit"] += 1
                else:
                    sd["wb_credit"] += credit
                    sd["wb_credit_recs"] += 1

    def model_add_all(bucket: dict, p_tok: int, hit: int, miss: int,
                      out_tok: int, tokens: int, tok_key: str, credit,
                      peak: bool, platform: bool) -> None:
        bucket[tok_key] += tokens
        bucket["all_requests"] += 1
        bucket["all_tokens"] += tokens
        bucket["all_prompt"] += p_tok
        bucket["all_hit"] += hit
        bucket["all_miss"] += miss
        bucket["all_output"] += out_tok
        bucket["all_peak" if peak else "all_offpeak"] += 1
        # 通用 no_credit 与 credit 同为平台口径：自付/本地调用本就不产生平台积分，不算“缺失”。
        if credit is None:
            if platform:
                bucket["no_credit"] += 1
        elif platform:
            bucket["credit"] += credit
            bucket["credit_recs"] += 1

    def apply(records, targets, sid: str, seen: set,
              sub_days: dict | None = None, m_sub: dict | None = None,
              sub_hours: dict | None = None, m_sub_hours: dict | None = None) -> None:
        nonlocal usage_records
        fallback = book.get("deepseek-flash") or BUILTIN_PRICE_BOOK["deepseek-flash"]
        for (model_raw, p_tok, hit, miss, out_tok, ts, mid, credit,
             rmid, cache_write) in records:
            if mid and mid in seen:
                continue
            if ts is not None:
                dt = datetime.fromtimestamp(ts / 1000, CN_TZ)
                day = dt.date().isoformat()
                # 细粒度窗口把「小时」留档的键换成相对窗口起点的槽位序号（0..287），
                # 其它日/模型/子 agent 小时桶代码原样复用；day 仍是真实自然日
                hour = int((ts - slot_origin) // slot_ms) if fine else dt.hour
            else:
                day = None
                hour = None
            if ctx.since or ctx.until:
                if day is None:
                    continue
                d0 = date.fromisoformat(day)
                if ctx.since and d0 < ctx.since:
                    continue
                if ctx.until and d0 > ctx.until:
                    continue
            # 整点小时窗口（24 小时导出）：无时间戳的记录无法定位到小时桶，直接排除
            if ctx.hour_start_ms is not None or ctx.hour_end_ms is not None:
                if ts is None:
                    continue
                if ctx.hour_start_ms is not None and ts < ctx.hour_start_ms:
                    continue
                if ctx.hour_end_ms is not None and ts >= ctx.hour_end_ms:
                    continue
            # 模型视图导出：在占用 messageId 之前筛掉其他模型，避免挤掉同 id 记录
            mode, canonical = classify_model(model_raw, rmid, endpoints)
            if model_filter and canonical != model_filter:
                continue
            # 区间内的记录才占用 messageId，避免区间外记录挤掉区间内同 id 的用量
            if mid:
                seen.add(mid)
            usage_records += 1
            tokens = p_tok + out_tok
            tok_key = {"platform": "tokens_wb", "self_api": "tokens_api",
                       "local": "tokens_local"}[mode]
            # 峰谷只取决于时间戳与模式（与定价无关），提前算好供全部记录统计
            if args.peak == "all":
                peak = True
            elif args.peak == "off":
                peak = False
            else:
                peak = is_peak(ts, ctx.holidays)
            mb = msb = mbh = msh = None
            platform = mode == "platform"
            if day:
                slot = all_daily.setdefault(sid, {}).setdefault(
                    day, {"requests": 0, "tokens": 0, "prompt": 0, "hit": 0,
                          "miss": 0, "output": 0, "models": {},
                          "credit": 0.0, "credit_recs": 0, "no_credit": 0})
                slot["requests"] += 1
                slot["tokens"] += tokens
                slot["prompt"] += p_tok
                slot["hit"] += hit
                slot["miss"] += miss
                slot["output"] += out_tok
                if credit is None:
                    if platform:
                        slot["no_credit"] += 1
                elif platform:
                    slot["credit"] += credit
                    slot["credit_recs"] += 1
                mv = slot["models"].setdefault(model_raw, [0, 0])
                mv[0] += 1
                mv[1] += tokens
                # 全局/会话日与小时桶统一累计三口径 tokens 与平台积分（自付/本地残留 credit 不计入）
                gb = daily_total.setdefault(day, new_daily())
                daily_bucket_list = [gb,
                                     daily_by_session.setdefault(sid, {})
                                     .setdefault(day, new_daily())]
                if hour is not None:
                    hdays = all_hourly_by_session_day.setdefault(sid, {})
                    hslot = hour_slot(hdays, day, hour, lambda: {
                        "requests": 0, "tokens": 0, "prompt": 0, "hit": 0,
                        "miss": 0, "output": 0, "models": {},
                        "credit": 0.0, "credit_recs": 0, "no_credit": 0})
                    hslot["requests"] += 1
                    hslot["tokens"] += tokens
                    hslot["prompt"] += p_tok
                    hslot["hit"] += hit
                    hslot["miss"] += miss
                    hslot["output"] += out_tok
                    if credit is None:
                        if platform:
                            hslot["no_credit"] += 1
                    elif platform:
                        hslot["credit"] += credit
                        hslot["credit_recs"] += 1
                    hm = hslot["models"].setdefault(model_raw, [0, 0])
                    hm[0] += 1
                    hm[1] += tokens
                    daily_bucket_list.append(
                        hour_slot(hourly_by_day, day, hour, new_daily))
                    daily_bucket_list.append(hour_slot(
                        hourly_by_session_day.setdefault(sid, {}), day, hour, new_daily))
                for bkt in daily_bucket_list:
                    bkt[tok_key] += tokens
                    bkt["all_requests"] += 1
                    bkt["all_tokens"] += tokens
                    bkt["all_prompt"] += p_tok
                    bkt["all_hit"] += hit
                    bkt["all_miss"] += miss
                    bkt["all_output"] += out_tok
                    bkt["all_peak" if peak else "all_offpeak"] += 1
                    if credit is None:
                        if platform:
                            bkt["no_credit"] += 1
                    elif platform:
                        bkt["credit"] += credit
                        bkt["credit_recs"] += 1
                # 单模型留档：日 / 会话×日 / 小时 / 会话×小时（含全部记录，含未定价与本地部署）
                mb = model_daily.setdefault(canonical, {}).setdefault(
                    day, new_model_bucket())
                msb = (model_daily_by_session.setdefault(canonical, {})
                       .setdefault(sid, {}).setdefault(day, new_model_bucket()))
                model_add_all(mb, p_tok, hit, miss, out_tok, tokens, tok_key, credit,
                              peak, platform)
                model_add_all(msb, p_tok, hit, miss, out_tok, tokens, tok_key, credit,
                              peak, platform)
                if hour is not None:
                    mbh = hour_slot(model_hourly_by_day.setdefault(canonical, {}),
                                    day, hour, new_model_bucket)
                    msh = hour_slot(model_hourly_by_session_day.setdefault(
                        canonical, {}).setdefault(sid, {}),
                        day, hour, new_model_bucket)
                    model_add_all(mbh, p_tok, hit, miss, out_tok, tokens, tok_key,
                                  credit, peak, platform)
                    model_add_all(msh, p_tok, hit, miss, out_tok, tokens, tok_key,
                                  credit, peak, platform)
                # 每日活动边界（含未定价/本地）：首末时间戳、请求数与 tokens
                db = day_bounds.get(day)
                if db is None:
                    db = day_bounds[day] = {"first_ts": ts, "last_ts": ts,
                                            "requests": 0, "tokens": 0}
                if ts is not None:
                    if ts < db["first_ts"]:
                        db["first_ts"] = ts
                    if ts > db["last_ts"]:
                        db["last_ts"] = ts
                db["requests"] += 1
                db["tokens"] += tokens
                # 会话级活动边界：账号投影时按 sid 重算当日边界，口径与全局 day_bounds 相同
                sdb = day_bounds_by_session.setdefault(sid, {}).get(day)
                if sdb is None:
                    sdb = day_bounds_by_session[sid][day] = {
                        "first_ts": ts, "last_ts": ts, "requests": 0, "tokens": 0}
                if ts is not None:
                    if ts < sdb["first_ts"]:
                        sdb["first_ts"] = ts
                    if ts > sdb["last_ts"]:
                        sdb["last_ts"] = ts
                sdb["requests"] += 1
                sdb["tokens"] += tokens
            sd = None
            msd = None
            sub_h = None
            msub_h = None
            if sub_days is not None and day:
                sd = sub_days.setdefault(day, new_sub_day())
                sub_add_all(sd, model_raw, p_tok, hit, miss, out_tok, tokens,
                            tok_key, credit, platform, peak)
                if hour is not None and sub_hours is not None:
                    sub_h = hour_slot(sub_hours, day, hour, new_sub_day)
                    sub_add_all(sub_h, model_raw, p_tok, hit, miss, out_tok, tokens,
                                tok_key, credit, platform, peak)
                if m_sub is not None:
                    msd = m_sub.setdefault(canonical, {}).setdefault(day, new_sub_day())
                    sub_add_all(msd, model_raw, p_tok, hit, miss, out_tok, tokens,
                                tok_key, credit, platform, peak)
                    if hour is not None and m_sub_hours is not None:
                        msub_h = hour_slot(m_sub_hours.setdefault(canonical, {}),
                                           day, hour, new_sub_day)
                        sub_add_all(msub_h, model_raw, p_tok, hit, miss, out_tok, tokens,
                                    tok_key, credit, platform, peak)
            for st in targets:
                st["all_requests"] += 1
                st["all_tokens"] += tokens
                st["all_prompt"] += p_tok
                st["all_hit"] += hit
                st["all_miss"] += miss
                st["all_output"] += out_tok
                st["all_peak" if peak else "all_offpeak"] += 1
                st["all_models"][model_raw] += 1
                st["model_tokens"][model_raw] += tokens
                st[tok_key] += tokens
                if credit is None:
                    if platform:
                        st["no_credit_records"] += 1
                elif platform:
                    st["credit"] += credit
                    st["credit_records"] += 1

            entry = None if mode == "local" else book.get(canonical)
            estimated = False
            if mode != "local" and entry is None:
                if args.all_models:
                    entry = fallback
                    estimated = True
                else:
                    bucket = excluded.setdefault(sid, {}).setdefault(model_raw, Counter())
                    bucket["requests"] += 1
                    bucket["tokens"] += tokens
                    prefix = {"platform": "wb", "self_api": "api"}.get(mode)
                    for st in targets:
                        st["unpriced"][model_raw] += 1
                        # 规范模型名（custom-local 取端点 id、平台取别名归一）单独留档：
                        # 模型小时留档键是规范名，按槽位/单模型展示未定价时必须按它匹配
                        st["unpriced_canon"][canonical] += 1
                        if prefix:
                            stat_add_scoped(st, prefix, model_raw, p_tok, hit,
                                            miss, out_tok, tokens, peak, credit)
                        if model_filter:
                            # 单模型视图/导出（--model-filter）：用量按全部记录统计，费用不折算，
                            # 与界面模型视图的显示口径一致（requests/total 含未定价用量）
                            st["requests"] += 1
                            st["models"][model_raw] += 1
                            st["prompt"] += p_tok
                            st["hit"] += hit
                            st["miss"] += miss
                            st["output"] += out_tok
                            st["total"] += tokens
                            st["peak_requests" if peak else "offpeak_requests"] += 1
                            if ts is not None:
                                st["first_ts"] = (ts if st["first_ts"] is None
                                                  else min(st["first_ts"], ts))
                                st["last_ts"] = (ts if st["last_ts"] is None
                                                 else max(st["last_ts"], ts))
                    # 未定价记录不计价，但仍属于真实平台/自付调用：口径字段始终补齐，
                    # 模型视图切平台/自付或每百积分切换模型时才有完整分子分母。
                    zrec = (model_raw, p_tok, hit, miss, out_tok, ts, mid)
                    if day and prefix:
                        daily_buckets = [
                            daily_total.setdefault(day, new_daily()),
                            daily_by_session.setdefault(sid, {}).setdefault(
                                day, new_daily()),
                        ]
                        if hour is not None:
                            daily_buckets.extend([
                                hour_slot(hourly_by_day, day, hour, new_daily),
                                hour_slot(hourly_by_session_day.setdefault(sid, {}),
                                          day, hour, new_daily),
                            ])
                        for bkt in daily_buckets:
                            if model_filter:
                                # 过滤导出按显示口径补齐通用流量（费用 0），保证聚合层一致。
                                bucket_add(bkt, zrec, 0.0, peak, 0.0, 0.0, mode=mode,
                                           credit=credit, model_raw=model_raw)
                            else:
                                scoped_add(bkt, zrec, peak, mode, credit, model_raw)
                    for bkt in (mb, msb, mbh, msh):
                        if bkt is None:
                            continue
                        if model_filter:
                            # 过滤导出按显示口径同时补齐单模型桶，保持“日桶可由模型桶求和还原”
                            bucket_add(bkt, zrec, 0.0, peak, 0.0, 0.0, mode=mode,
                                       credit=credit, model_raw=model_raw)
                        else:
                            scoped_add(bkt, zrec, peak, mode, credit, model_raw)
                    for bkt in (sd, sub_h, msd, msub_h):
                        if bkt is not None:
                            scoped_add(bkt, zrec, peak, mode, credit, model_raw)
                    continue
            cost = 0.0
            if mode != "local" and entry is not None:
                rate = entry["peak"] if (peak and entry.get("peak")) else entry
                cost = (hit / 1e6 * rate["hit"] + miss / 1e6 * rate["miss"]
                        + out_tok / 1e6 * rate["out"])
                cw = entry.get("cache_write")
                if cw and cache_write:
                    price_5m = cw.get("5m")
                    cw_price = price_5m if price_5m is not None else cw.get("1h")
                    cost += cache_write / 1e6 * float(cw_price or 0.0)
            cost_wb = cost if mode == "platform" else 0.0
            cost_api = cost if mode == "self_api" else 0.0
            rec = (model_raw, p_tok, hit, miss, out_tok, ts, mid)
            for st in targets:
                st["requests"] += 1
                st["models"][model_raw] += 1
                st["prompt"] += p_tok
                st["hit"] += hit
                st["miss"] += miss
                st["output"] += out_tok
                st["total"] += tokens
                st["cost"] += cost
                st["cost_wb"] += cost_wb
                st["cost_api"] += cost_api
                if estimated:
                    st["estimated"][model_raw] += 1
                st["peak_requests" if peak else "offpeak_requests"] += 1
                prefix = {"platform": "wb", "self_api": "api"}.get(mode)
                if prefix:
                    stat_add_scoped(st, prefix, model_raw, p_tok, hit, miss,
                                    out_tok, tokens, peak, credit)
                if ts is not None:
                    st["first_ts"] = ts if st["first_ts"] is None else min(st["first_ts"], ts)
                    st["last_ts"] = ts if st["last_ts"] is None else max(st["last_ts"], ts)
            if sd is not None:
                sub_add_priced(sd, model_raw, p_tok, hit, miss, out_tok, tokens,
                               cost, cost_wb, cost_api, peak, mode, credit)
                if sub_h is not None:
                    sub_add_priced(sub_h, model_raw, p_tok, hit, miss, out_tok, tokens,
                                   cost, cost_wb, cost_api, peak, mode, credit)
            if msd is not None:
                sub_add_priced(msd, model_raw, p_tok, hit, miss, out_tok, tokens,
                               cost, cost_wb, cost_api, peak, mode, credit)
                if msub_h is not None:
                    sub_add_priced(msub_h, model_raw, p_tok, hit, miss, out_tok, tokens,
                                   cost, cost_wb, cost_api, peak, mode, credit)
            if day:
                bucket_add(daily_total.setdefault(day, new_daily()), rec, cost, peak,
                           cost_wb, cost_api, mode=mode, credit=credit,
                           model_raw=model_raw)
                bucket_add(daily_by_session.setdefault(sid, {}).setdefault(
                    day, new_daily()), rec, cost, peak, cost_wb, cost_api,
                    mode=mode, credit=credit, model_raw=model_raw)
                # 单模型桶与全量桶同一 rec/成本口径，求和后应逐字段相等
                for bkt in (mb, msb, mbh, msh):
                    if bkt is None:
                        continue
                    bucket_add(bkt, rec, cost, peak, cost_wb, cost_api,
                               mode=mode, credit=credit, model_raw=model_raw)
                    if estimated:
                        bkt["estimated"] += 1
                if hour is not None:
                    bucket_add(hour_slot(hourly_by_day, day, hour, new_daily),
                               rec, cost, peak, cost_wb, cost_api,
                               mode=mode, credit=credit, model_raw=model_raw)
                    bucket_add(hour_slot(hourly_by_session_day.setdefault(sid, {}),
                                         day, hour, new_daily), rec, cost, peak,
                               cost_wb, cost_api, mode=mode, credit=credit,
                               model_raw=model_raw)

    for path in files:
        sid = path.stem
        if sid in ctx.excluded_active:
            continue
        fs = read_file_cached(path)
        if fs.sig[0] in ("missing", "error"):
            read_errors += 1
            acct = _account_of(sid)
            read_errors_by_account[acct] = read_errors_by_account.get(acct, 0) + 1
            if fs.sig[0] == "error":
                # 文件存在但本轮读取失败（瞬时 IO/类型异常）：保留 sid 供 GUI 不误关详情窗口
                read_error_sids.add(sid)
            continue
        scanned.add(_file_cache_key(path))
        db_meta = ctx.meta.get(sid, {})
        title = _sanitize_text(str(db_meta.get("title") or "")) or path.parent.name
        if fs.title and (not title or title == path.parent.name):
            title = fs.title
        # 先确定最终标题再聚合，避免 --title 过滤前就把排除会话写入日/时/模型桶
        if args.title and args.title not in title:
            continue
        st = new_stat(sid)
        st["title"] = title
        st["status"] = str(db_meta.get("status") or "")
        st["account"] = str(db_meta.get("account") or "")
        seen: set[str] = set()
        apply(fs.records, [st], sid, seen)
        # 使用总时长：主文件事件/工具区间 + 各子 agent 文件事件/工具区间归属同一父会话 sid
        usage_activity = list(fs.activity_times)
        usage_spans = list(fs.tool_spans)
        usage_sig: list = [fs.sig]

        # 该会话自己拉起的子 agent（团队成员）
        subs = []
        for sp in sub_map.get(sid, []):
            sf = read_file_cached(sp, capture_label=True)
            if sf.sig[0] in ("missing", "error"):
                read_errors += 1
                read_errors_by_account[st["account"]] = read_errors_by_account.get(
                    st["account"], 0) + 1
                continue
            scanned.add(_file_cache_key(sp, True))
            usage_activity.extend(sf.activity_times)
            usage_spans.extend(sf.tool_spans)
            usage_sig.append((sp.stem, sf.sig))
            sub = new_stat(sp.stem)
            sub["title"] = sf.label or sf.title or sp.stem.replace("agent-", "")[:8]
            sub_days: dict[str, dict] = {}
            sub_hours: dict[str, dict] = {}
            m_sub: dict[str, dict] = {}
            m_sub_hours: dict[str, dict] = {}
            apply(sf.records, [st, sub], sid, seen, sub_days=sub_days, m_sub=m_sub,
                  sub_hours=sub_hours, m_sub_hours=m_sub_hours)
            if sub["all_requests"]:
                subs.append(sub)
                if sub_days:
                    sub_daily.setdefault(sid, {})[sp.stem] = sub_days
                    sub_hourly.setdefault(sid, {})[sp.stem] = sub_hours
                for m, days in m_sub.items():
                    sub_model_daily.setdefault(m, {}).setdefault(sid, {})[sp.stem] = days
                for m, hours in m_sub_hours.items():
                    sub_model_hourly.setdefault(m, {}).setdefault(sid, {})[sp.stem] = hours
        if subs:
            seen_titles: dict[str, int] = {}
            for sub in subs:
                t = sub["title"]
                seen_titles[t] = seen_titles.get(t, 0) + 1
                if seen_titles[t] > 1:
                    sub["title"] = f"{t} #{seen_titles[t]}"
            st["subagents"] = len(subs)
            st["sub_requests"] = sum(x["requests"] for x in subs)
            st["sub_tokens"] = sum(x["total"] for x in subs)
            st["sub_cost"] = sum(x["cost"] for x in subs)
            subagents[sid] = subs

        if args.title and args.title not in st["title"]:
            excluded.pop(sid, None)
            continue
        if st["all_requests"]:
            stats[sid] = st
        if usage_activity or usage_spans:
            sig_key = tuple(usage_sig)
            with _FILE_CACHE_LOCK:
                cached_usage = _USAGE_MERGE_CACHE.get(sid)
            if cached_usage is not None and cached_usage[0] == sig_key:
                intervals, ev_days, sp_days = cached_usage[1], cached_usage[2], cached_usage[3]
            else:
                intervals = _merge_usage_intervals(usage_activity, usage_spans)
                ev_days, sp_days = _usage_day_counts(usage_activity, usage_spans)
                with _FILE_CACHE_LOCK:
                    _USAGE_MERGE_CACHE[sid] = (sig_key, intervals, ev_days, sp_days)
            if intervals:
                usage_intervals_by_session[sid] = intervals
                usage_event_count_by_session_day[sid] = ev_days
                usage_tool_span_count_by_session_day[sid] = sp_days
                usage_account_by_session[sid] = st["account"]

    # 只保留本轮实际扫描到的文件，避免缓存无限增长
    with _FILE_CACHE_LOCK:
        for k in [k for k in _FILE_CACHE if k not in scanned]:
            _FILE_CACHE.pop(k, None)
        for k in [k for k in _USAGE_MERGE_CACHE if k not in usage_intervals_by_session]:
            _USAGE_MERGE_CACHE.pop(k, None)

    rows = sorted(stats.values(), key=lambda s: s["cost"], reverse=True)
    total = new_stat("TOTAL")
    for s in rows:
        _accumulate_total(total, s)
    hit_rate = 100 * total["hit"] / total["prompt"] if total["prompt"] else 0.0
    # 兼容字段：当日视图直接引用按日留档里的今天，不再单独维护一份
    today_hourly = hourly_by_day.get(today, {})
    today_hourly_by_session = {sid: days[today] for sid, days in hourly_by_session_day.items()
                               if today in days}
    today_all_hourly = {sid: days[today]
                        for sid, days in all_hourly_by_session_day.items() if today in days}
    return Snapshot(
        rows=rows, total=total, excluded=excluded, files=len(files),
        usage_records=usage_records, read_errors=read_errors,
        elapsed=time.perf_counter() - started,
        scanned_at=time.time(), hit_rate=hit_rate,
        daily_total=daily_total, daily_by_session=daily_by_session,
        today=today, hourly_total=today_hourly, hourly_by_session=today_hourly_by_session,
        hourly_total_by_day=hourly_by_day, hourly_by_session_day=hourly_by_session_day,
        subagents=subagents, sub_daily=sub_daily, sub_hourly=sub_hourly, sub_files=sub_files,
        all_daily_by_session=all_daily, all_hourly_by_session=today_all_hourly,
        all_hourly_by_session_day=all_hourly_by_session_day,
        model_daily_total=model_daily, model_daily_by_session=model_daily_by_session,
        model_hourly_by_day=model_hourly_by_day,
        model_hourly_by_session_day=model_hourly_by_session_day,
        sub_model_daily=sub_model_daily,
        sub_model_hourly=sub_model_hourly,
        day_bounds=day_bounds,
        day_bounds_by_session=day_bounds_by_session,
        usage_intervals_by_session=usage_intervals_by_session,
        usage_event_count_by_session_day=usage_event_count_by_session_day,
        usage_tool_span_count_by_session_day=usage_tool_span_count_by_session_day,
        usage_account_by_session=usage_account_by_session,
        files_by_account=files_by_account,
        sub_files_by_account=sub_files_by_account,
        read_errors_by_account=read_errors_by_account,
        read_error_sids=read_error_sids,
        window_start_ms=int(ctx.hour_start_ms or 0) if fine else 0,
        window_end_ms=int(ctx.hour_end_ms or 0) if fine else 0,
        slot_origin_ms=int(slot_origin) if fine else 0,
        slot_bucket_ms=int(slot_ms) if fine else 0,
    )


def compute_delta(prev: Snapshot, cur: Snapshot) -> dict:
    """两次快照之间的增量，含变化最明显的会话。"""
    a, b = prev.total, cur.total
    prev_map = {s["sid"]: s for s in prev.rows}
    changed = []
    for s in cur.rows:
        old = prev_map.get(s["sid"])
        d_tokens = s["total"] - (old["total"] if old else 0)
        d_cost = s["cost"] - (old["cost"] if old else 0.0)
        if d_tokens > 0 or d_cost > 0:
            changed.append((s["title"], d_tokens, d_cost))
    changed.sort(key=lambda x: -x[1])
    return {
        "requests": b["requests"] - a["requests"],
        "tokens": b["total"] - a["total"],
        "cost": b["cost"] - a["cost"],
        "changed": changed[:3],
    }


def other_models(stat: dict) -> list[str]:
    """当前价表下无法定价、只统计标注的模型名。"""
    return list(stat.get("unpriced") or {})


def build_report(ctx: Context, snap: Snapshot, delta: dict | None = None,
                 watch: dict | None = None) -> str:
    args = ctx.args
    total, rows = snap.total, snap.rows
    W = 105
    lines = ["=" * W,
             f" WorkBuddy Token 费用统计  v{VERSION}" + ("   [实时刷新]" if watch else ""),
             "=" * W,
             f" 数据目录 : {ctx.root}",
             f" 会话文件 : {snap.files} 个 jsonl + {snap.sub_files} 个子 agent / "
             f"{snap.usage_records:,} 条用量记录，"
             f"纳入统计 {len(rows)} 个会话 / {total['requests']:,} 次请求",
             " 计价模型 : 按实际模型动态计价（官方价表：缓存命中 / 未命中 / 输出）"
             + ("；未定价模型按 Flash 价估算" if args.all_models else ""),
             f" 价格来源 : {ctx.price_source}  |  时段模式: {args.peak}",
             " 计价特例 : DeepSeek 分峰谷价；Kimi 另含缓存写入（5min/1h）"]
    model_filter = canonical_model(str(getattr(args, "model_filter", "") or ""))
    if model_filter:
        lines.append(f" 模型视图 : {model_filter}（仅统计该模型，其余模型记录不计入）")
    snap_account = str(getattr(snap, "account", "") or "")
    if snap_account:
        who = "未归属账号" if snap_account == UNASSIGNED_ACCOUNT else snap_account
        lines.append(f" 账号过滤 : {who}（仅统计该账号的会话）")
    has_hour_window = ctx.hour_start_ms is not None or ctx.hour_end_ms is not None
    if ctx.since or ctx.until:
        span_from = ctx.since.isoformat() if ctx.since else "最早"
        span_to = ctx.until.isoformat() if ctx.until else "最新"
        if has_hour_window:
            # 小时窗口下 since/until 只用于定位日期，实际统计范围以下方「小时窗口」为准
            lines.append(f" 日期定位 : {span_from} 至 {span_to}（窗口覆盖的自然日，实际统计见小时窗口）")
        else:
            lines.append(f" 统计区间 : {span_from} 至 {span_to}（含首尾，北京时间自然日）")
    if has_hour_window:
        hs, he = hour_window_bounds_text(ctx.hour_start_ms, ctx.hour_end_ms)
        lines.append(f" 小时窗口 : {hs} 至 {he}（左闭右开整点小时，仅统计窗口内记录）")
    if ctx.meta_note:
        lines.append(f" 提示     : {ctx.meta_note}")
    if args.exclude_current and ctx.active_ids:
        lines.append(f" 已排除   : {len(ctx.active_ids)} 个当前活跃窗口")
    elif ctx.active_ids:
        lines.append(f" 活跃窗口 : {len(ctx.active_ids)} 个已纳入统计（--exclude-current 可排除）")
    if args.peak == "auto" and not ctx.holidays:
        lines.append(" 提示     : 法定节假日未指定，按普通工作日处理；可用 --holidays 补充日期")
    lines.append("-" * W)

    if args.list:
        for i, s in enumerate(rows, 1):
            top = s["models"].most_common(1)
            label = top[0][0] if top else "未定价"
            req = f"{s['requests']} 次请求"
            if not s["requests"] and s.get("all_requests"):
                req = f"0 次计费 / {s['all_requests']} 次未定价"
            lines.append(f" {i:>3}. {s['title']}  [{label}]  {req}")
    else:
        lines.append(
            f" {'#':>3}  {pad('会话标题', 28)}  {pad('请求', 7)}{pad('输入', 11)}"
            f"{pad('命中率', 10)}{pad('输出', 10)}{pad('总Token', 12)}"
            f"{pad('积分', 9)}{pad('费用(元)', 10)}"
        )
        lines.append("-" * W)
        shown = rows if args.top == 0 else rows[: args.top]
        for i, s in enumerate(shown, 1):
            r = 100 * s["hit"] / s["prompt"] if s["prompt"] else 0.0
            if other_models(s):
                mark = "!"
            elif s.get("estimated"):
                mark = "+"
            else:
                mark = " "
            lines.append(
                f"{mark}{i:>3}  {pad(clip(s['title'], 28), 28)}  "
                f"{pad(str(s['requests']), 7)}"
                f"{pad(fmt_num(s['prompt']), 11)}"
                f"{pad(f'{r:.2f}%', 10)}"
                f"{pad(fmt_num(s['output']), 10)}"
                f"{pad(fmt_num(s['total']), 12)}"
                f"{pad(fmt_credit(s), 9)}"
                f"{s['cost']:>10.4f}"
            )
        if args.top > 0 and len(rows) > args.top:
            lines.append(f"      ... 另有 {len(rows) - args.top} 个会话未显示（--top 0 查看全部）")
        lines.append("-" * W)
        lines.append(
            f" 合计     : 输入 {total['prompt']:,}（命中 {total['hit']:,} / 未命中 {total['miss']:,}）"
            f"  输出 {total['output']:,}  总计 {total['total']:,} tokens"
        )
        lines.append(f" 整体缓存命中率 : {snap.hit_rate:.4f}%")
        lines.append(f" 峰/闲请求数   : {total['peak_requests']} / {total['offpeak_requests']}")
        lines.append(f" 折算费用合计 : {total['cost']:.4f} 元"
                     + ("（未定价模型按 Flash 价估算）" if args.all_models else ""))
        lines.append(f"   平台调用   : {total['cost_wb']:.4f} 元（与积分对应）")
        if total.get("cost_api"):
            lines.append(f"   自付 API   : {total['cost_api']:.4f} 元（custom-local 公网端点，按对应厂商价）")
        if total.get("tokens_local"):
            lines.append(f"   本地部署   : {total['tokens_local']:,} tokens（成本 0，不计入金额）")
        if total["credit_records"]:
            tail = f"（含全部模型的实际扣减，{total['no_credit_records']} 条无积分记录未计入）" \
                if total["no_credit_records"] else "（含全部模型的实际扣减）"
            lines.append(f" 积分合计     : {total['credit']:,.2f} 积分{tail}")
        if total["subagents"]:
            lines.append(
                f" 子 agent : {sum(1 for s in rows if s['subagents'])} 个会话共 "
                f"{total['subagents']} 个子 agent · 计入 {total['sub_requests']:,} 次请求 / "
                f"{fmt_num(total['sub_tokens'])} tokens / {total['sub_cost']:.4f} 元"
            )
        agg: dict[str, dict] = {}
        src = "estimated" if args.all_models else "unpriced"
        for s in rows:
            for model, n in (s.get(src) or {}).items():
                a = agg.setdefault(model, {"requests": 0, "tokens": 0})
                a["requests"] += n
                a["tokens"] += s["model_tokens"].get(model, 0)
        if agg:
            parts = ", ".join(
                f"{k} {v['requests']}次/{fmt_num(v['tokens'])}"
                for k, v in sorted(agg.items(), key=lambda x: -x[1]["tokens"])
            )
            tag = "已按 Flash 价估算" if args.all_models else "未定价，仅统计标注"
            lines.append(f" 未定价模型 : {parts}（{tag}）")
        if any(other_models(s) for s in rows):
            lines.append(" ! 标记的会话使用过价表未覆盖的模型，tokens 已统计、费用未计入")
        if any(s.get("estimated") for s in rows):
            lines.append(" + 标记的会话含未定价模型，已按 Flash 价估算（非真实成本）")
        if any(s.get("no_credit_records") and s.get("credit_records") for s in rows):
            lines.append(" * 积分列带星号的会话有记录缺少 credit 字段，这部分未计入积分合计")
    if snap.read_errors:
        lines.append(f" 警告     : {snap.read_errors} 个文件无法读取")

    if watch:
        ts = datetime.fromtimestamp(snap.scanned_at, CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        lines.append("-" * W)
        price_note = ("价表更新于 " + datetime.fromtimestamp(
            ctx.price_time, CN_TZ).strftime("%m-%d %H:%M")) if ctx.price_time else "使用内置价表"
        lines.append(
            f" 实时模式  : 每 {watch['interval']:g}s 刷新 | 第 {watch['round']} 次 | "
            f"{ts} | 扫描 {snap.elapsed:.2f}s | {price_note} | Ctrl+C 退出"
        )
        if delta is None:
            lines.append(" 本次增量  : 首次快照，从下一次刷新开始计算增量")
        else:
            lines.append(
                f" 本次增量  : {'+' if delta['requests'] >= 0 else ''}{delta['requests']} 次请求 / "
                f"{'+' if delta['tokens'] >= 0 else ''}{delta['tokens']:,} tokens / "
                f"{'+' if delta['cost'] >= 0 else ''}{delta['cost']:.4f} 元"
            )
            for title, d_tokens, d_cost in delta["changed"]:
                cost_sign = "+" if d_cost >= 0 else ""
                lines.append(f"    · {clip(title, 30)}  +{d_tokens:,} tokens  "
                             f"{cost_sign}{d_cost:.4f} 元")
            if not delta["changed"]:
                lines.append("    · 无变化")
        if watch.get("exports"):
            lines.append(f" 导出同步  : {watch['exports']}")
    lines.append("=" * W)
    return "\n".join(lines) + "\n"


def _csv_text(value) -> str:
    """防止日志里的会话标题/模型名被表格软件当作公式执行（CSV injection）。"""
    s = str(value or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def export_files(ctx: Context, snap: Snapshot, quiet: bool = False) -> list[str]:
    args = ctx.args
    msgs: list[str] = []
    rows, total = snap.rows, snap.total
    snap_account = str(getattr(snap, "account", "") or "")
    if args.csv:
        try:
            with open(args.csv, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["session_id", "title", "status", "model", "requests",
                            "prompt_tokens", "cache_hit_tokens", "cache_miss_tokens",
                            "output_tokens", "total_tokens", "hit_rate_pct",
                            "peak_requests", "offpeak_requests", "cost_cny", "cost_wb_cny",
                            "sub_agents", "sub_requests", "sub_tokens", "sub_cost_cny",
                            "other_models", "credits", "credit_records",
                            "no_credit_records", "cost_api_cny", "tokens_api",
                            "tokens_local", "account"])
                for s in rows:
                    other = s.get("estimated") if args.all_models else s.get("unpriced")
                    w.writerow([_csv_text(s["sid"]), _csv_text(s["title"]), _csv_text(s["status"]),
                                _csv_text(",".join(m for m, _ in s["models"].most_common())),
                                s["requests"], s["prompt"], s["hit"], s["miss"],
                                s["output"], s["total"],
                                f"{100 * s['hit'] / s['prompt']:.4f}" if s["prompt"] else "",
                                s["peak_requests"], s["offpeak_requests"],
                                f"{s['cost']:.6f}", f"{s['cost_wb']:.6f}",
                                s["subagents"], s["sub_requests"], s["sub_tokens"],
                                f"{s['sub_cost']:.6f}",
                                _csv_text(";".join(f"{m}:{n}" for m, n in (other or {}).items())),
                                f"{s['credit']:.4f}" if s["credit_records"] else "",
                                s["credit_records"], s["no_credit_records"],
                                f"{s['cost_api']:.6f}", s["tokens_api"],
                                s["tokens_local"], _csv_text(s.get("account") or "")])
            msgs.append(f"CSV -> {Path(args.csv).resolve()}")
        except (OSError, UnicodeError) as exc:
            msgs.append(f"[错误] CSV 导出失败: {exc}")
    if args.json:
        payload = {
            "version": VERSION, "root": str(ctx.root), "price_source": ctx.price_source,
            "price_book_cny_per_million": ctx.price_book, "peak_mode": args.peak,
            "model_scope": "all_models_estimate" if args.all_models else "per_model",
            "since": ctx.since.isoformat() if ctx.since else None,
            "until": ctx.until.isoformat() if ctx.until else None,
            "hour_window": (
                {"start_ms": ctx.hour_start_ms, "end_ms": ctx.hour_end_ms,
                 "start": hour_window_bounds_text(ctx.hour_start_ms, ctx.hour_end_ms)[0],
                 "end": hour_window_bounds_text(ctx.hour_start_ms, ctx.hour_end_ms)[1]}
                if ctx.hour_start_ms is not None or ctx.hour_end_ms is not None else None),
            "model_filter": canonical_model(
                str(getattr(args, "model_filter", "") or "")) or None,
            "account": snap_account or None,
            "scanned_at": snap.scanned_at,
            "total": {**{k: v for k, v in total.items()
                         if k not in ("title", "models", "sid", "all_models", "model_tokens",
                                      "unpriced", "estimated")},
                      "all_models": dict(total["all_models"]),
                      "model_tokens": dict(total["model_tokens"]),
                      "unpriced_models": dict(total["unpriced"]),
                      "estimated_models": dict(total["estimated"])},
            "total_hit_rate_pct": round(snap.hit_rate, 4),
            "daily": snap.daily_total,
            "today": snap.today,
            "hourly_today": snap.hourly_total,
            "hourly_by_day": {
                day: {str(hour): bucket for hour, bucket in sorted(hours.items())}
                for day, hours in sorted(snap.hourly_total_by_day.items())
            },
            "sessions": [
                {**{k: v for k, v in s.items()
                    if k not in ("models", "all_models", "model_tokens",
                                 "unpriced", "estimated")},
                 "models": dict(s["models"]),
                 "all_models": dict(s["all_models"]),
                 "model_tokens": dict(s["model_tokens"]),
                 "unpriced_models": dict(s.get("unpriced") or {}),
                 "estimated_models": dict(s.get("estimated") or {}),
                 "subagents_detail": [
                     {"id": a["sid"], "name": a["title"],
                      "requests": a["requests"], "tokens": a["total"],
                      "cost_cny": round(a["cost"], 6),
                      "cost_wb_cny": round(a.get("cost_wb", 0.0), 6),
                      "cost_api_cny": round(a.get("cost_api", 0.0), 6),
                      "credits": round(a["credit"], 4),
                      "credit_records": a["credit_records"],
                      "no_credit_records": a["no_credit_records"],
                      "models": dict(a["models"])}
                     for a in snap.subagents.get(s["sid"], [])
                 ]}
                for s in rows
            ],
        }
        try:
            Path(args.json).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
            msgs.append(f"JSON -> {Path(args.json).resolve()}")
        except (OSError, UnicodeError) as exc:
            msgs.append(f"[错误] JSON 导出失败: {exc}")
    if not quiet:
        for m in msgs:
            print(m)
    return msgs


def watch_loop(ctx: Context, interval: float, pause_on_exit: bool = False) -> int:
    """持续重扫、原地重绘，并显示相邻两次快照之间的增量。"""
    account, account_error = resolve_account_arg(
        ctx.meta, getattr(ctx.args, "account", ""))
    if account_error:
        print(f"[错误] {account_error}")
        return 2
    vt = enable_vt_mode()
    prev: Snapshot | None = None
    round_no = 0
    failed_exports = False
    last_export_errors: list[str] | None = None
    exports = ", ".join(p for p in (ctx.args.csv, ctx.args.json) if p)
    try:
        while True:
            snap = project_account_snapshot(collect(ctx), account)
            delta = compute_delta(prev, snap) if prev else None
            round_no += 1
            report = build_report(ctx, snap, delta=delta,
                                  watch={"interval": interval, "round": round_no,
                                         "exports": exports})
            msgs = export_files(ctx, snap, quiet=True)
            bad = [m for m in msgs if m.startswith("[错误]")]
            if bad:
                failed_exports = True
                if bad != last_export_errors:
                    for m in bad:
                        print(m, file=sys.stderr, flush=True)
            last_export_errors = bad or None
            if vt:
                sys.stdout.write("\033[H\033[J")
            else:
                os.system("cls")
            sys.stdout.write(report)
            sys.stdout.flush()
            prev = snap
            if ctx.args.count and round_no >= ctx.args.count:
                print(f"\n已完成 {round_no} 次重扫，退出实时模式。")
                break
            try:
                _SLEEP(interval)
            except (OverflowError, ValueError):
                # time_t 装不下或间隔为 NaN/负数（直接调用 watch_loop 才会出现）时退化为默认节奏，不中断实时循环
                _SLEEP(3.0)
    except KeyboardInterrupt:
        print("\n实时刷新已停止。")
    if pause_on_exit and not ctx.args.no_pause:
        try:
            input("按回车键退出...")
        except (EOFError, KeyboardInterrupt):
            pass
    return 2 if failed_exports else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="统计 WorkBuddy 各窗口会话的 token 用量，按实际模型与各厂商官方定价动态折算费用",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  WorkBuddyTokenCost.exe                          默认：每 3 秒重扫，实时刷新（Ctrl+C 退出）\n"
            "  WorkBuddyTokenCost.exe --watch 1                 每秒重扫一次\n"
            "  WorkBuddyTokenCost.exe --once                    只扫描一次后退出（脚本/管道用）\n"
            "  WorkBuddyTokenCost.exe --once --update-pricing   先联网拉取各厂商官方定价，再出报表\n"
            "  WorkBuddyTokenCost.exe --once --offline --no-pause --top 0\n"
        ),
    )
    ap.add_argument("--root", default=str(Path.home() / ".workbuddy"),
                    help="WorkBuddy 数据根目录，默认 ~/.workbuddy")
    ap.add_argument("--title", default="", help="只统计标题包含该关键词的会话")
    ap.add_argument("--all-models", action="store_true",
                    help="未定价模型按 deepseek-flash 价估算（结果标注为估算）")
    ap.add_argument("--model-filter", default="",
                    help="只统计单个规范模型（如 deepseek-flash / glm-5.3-flash，别名自动归一）")
    ap.add_argument("--account", default="",
                    help="只统计指定账号的会话（user_id 全量或唯一前缀；all/*=全部账号，"
                         "__unassigned__=未归属账号；默认全部）")
    ap.add_argument("--include-pro", action="store_true",
                    help="已废弃（保留兼容）：deepseek-v4-pro 现按官方价单独计价")
    ap.add_argument("--exclude-current", action="store_true",
                    help="排除当前活跃窗口；默认统计全部窗口（含活跃窗口）")
    ap.add_argument("--peak", choices=("auto", "all", "off"), default="auto",
                    help="auto=按请求时间戳判峰谷（默认）；all=全按高峰；off=全按闲时")
    ap.add_argument("--since", default="", help="只统计该日期(YYYY-MM-DD)起的请求")
    ap.add_argument("--until", default="", help="只统计该日期(YYYY-MM-DD)止的请求")
    ap.add_argument("--holidays", default="",
                    help="逗号分隔的法定节假日 YYYY-MM-DD，这些日期按闲时计价")
    ap.add_argument("--offline", action="store_true",
                    help="不联网，只使用内置价表（不读在线更新缓存）")
    ap.add_argument("--update-pricing", action="store_true",
                    help="启动前手动联网拉取各模型厂商官方定价并更新本地价表")
    ap.add_argument("--top", type=int, default=20, help="表格显示前 N 个会话，0=全部（默认 20）")
    ap.add_argument("--watch", nargs="?", const=3.0, type=float, default=0.0, metavar="SEC",
                    help="实时刷新的间隔秒数（默认 3 秒，范围 0.1~86400；不带 --once 时即默认模式）")
    ap.add_argument("--once", action="store_true",
                    help="只扫描一次后退出；不加此参数则持续实时刷新")
    ap.add_argument("--count", type=int, default=0,
                    help="实时模式重扫 N 次后退出（0=持续，默认 0）")
    ap.add_argument("--price-refresh", type=float, default=600.0, metavar="SEC",
                    help="已废弃（保留兼容）：价格仅在手动 --update-pricing 时更新")
    ap.add_argument("--csv", default="", help="导出逐会话明细到 CSV 文件（实时模式下每轮覆盖）")
    ap.add_argument("--json", default="", help="导出汇总结果为 JSON 文件（实时模式下每轮覆盖）")
    ap.add_argument("--list", action="store_true", help="只列出会话，不计算金额")
    ap.add_argument("--pause", action="store_true", help="强制在结束前等待回车")
    ap.add_argument("--no-pause", action="store_true", help="结束前不等待回车")
    ap.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    return ap


def main() -> int:
    setup_console()
    args = build_parser().parse_args()
    root = Path(args.root).expanduser().resolve()
    if not (root / "projects").is_dir():
        print(f"[错误] 未找到会话目录: {root / 'projects'}")
        print("       请用 --root 指定 WorkBuddy 数据根目录（含 projects 子目录）。")
        return 2
    if (not math.isfinite(args.watch) or args.watch < 0
            or args.count < 0 or args.top < 0):
        print("[错误] --watch / --count / --top 不能为负数或非有限值")
        return 2
    # 0 表示未指定（沿用默认 3 秒）；显式给出时限制范围，避免微秒级忙等或 time.sleep 溢出崩溃
    if args.watch and not (MIN_WATCH_INTERVAL <= args.watch <= MAX_WATCH_INTERVAL):
        print(f"[错误] --watch 需在 {MIN_WATCH_INTERVAL:g} ~ {MAX_WATCH_INTERVAL:g} 秒之间"
              "（不指定或 0 表示默认 3 秒）")
        return 2
    if args.offline and args.update_pricing:
        print("[错误] --offline 与 --update-pricing 不能同时使用")
        return 2
    try:
        since, until = parse_date_bounds(args.since, args.until)
        holidays = parse_holidays(args.holidays)
    except ValueError as exc:
        print(f"[错误] {exc}")
        return 2

    refreshed = None
    if args.update_pricing:
        base_book, _, _ = load_price_book(use_cache=True)
        refreshed = refresh_price_book(base_book, timeout=10.0)
        print(refresh_summary_text(refreshed))
        for vendor in refreshed["vendors"]:
            if not vendor["ok"]:
                print(f"  [{vendor['name']}] {vendor['error']}")
    price_book, price_source, price_time = load_price_book(use_cache=not args.offline)
    if (refreshed and refreshed.get("ok") and not refreshed.get("cache_saved")
            and isinstance(refreshed.get("book"), dict)):
        # 缓存写入失败时本次运行仍使用刚拉取到的内存价表，避免「显示成功但仍旧价」
        price_book = refreshed["book"]
        price_source = (f"在线价表（本次更新 {refreshed.get('ok', 0)} 家 · "
                        f"缓存写入失败）")
        price_time = float(refreshed.get("updated_at") or time.time())
    meta, meta_note = load_session_meta(root / "workbuddy.db")
    account, account_error = resolve_account_arg(meta, getattr(args, "account", ""))
    if account_error:
        print(f"[错误] {account_error}")
        return 2
    args.account = account
    active_ids = load_active_ids(root / "sessions")
    ctx = Context(
        args=args, root=root, price_book=price_book, price_source=price_source,
        price_time=price_time, meta=meta, meta_note=meta_note,
        active_ids=active_ids,
        excluded_active=active_ids if args.exclude_current else set(),
        since=since, until=until,
        holidays=holidays,
        endpoints=load_model_endpoints(root),
    )

    if not args.once:
        interval = args.watch if args.watch > 0 else 3.0
        pause_on_exit = args.pause or (len(sys.argv) == 1)
        return watch_loop(ctx, interval, pause_on_exit=pause_on_exit)

    snap = project_account_snapshot(collect(ctx), args.account)
    sys.stdout.write(build_report(ctx, snap))
    msgs = export_files(ctx, snap)
    export_failed = any(m.startswith("[错误]") for m in msgs)
    if args.pause or (len(sys.argv) == 1 and not args.no_pause):
        try:
            input("\n按回车键退出...")
        except (EOFError, KeyboardInterrupt):
            pass
    return 2 if export_failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
