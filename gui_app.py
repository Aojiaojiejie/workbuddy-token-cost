#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WorkBuddy Token 费用看板 —— 图形界面版（PySide6 / Qt6）。

深色数据看板：KPI 卡片 + 可切换指标的时间序列柱状图 + 任务明细表。
点击任意任务行，会打开该任务独立的图表窗口（今天或自定义单日按小时、其余按天）。
数据全部只读自 ~/.workbuddy，定价复用 token_cost.py。
"""

from __future__ import annotations

import argparse
import calendar
import copy
import math
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QIcon, QLinearGradient, QPainter,
    QPainterPath, QPalette, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMenu,
    QMessageBox, QPushButton, QSizeGrip, QSizePolicy, QStyle, QStyledItemDelegate,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import token_cost as core

VERSION = core.VERSION
FONT = "Microsoft YaHei UI"
NUM = "Segoe UI"

# ---------------------------------------------------------------- 配色
BG = "#0B0E13"
SURFACE = "#141920"
SURFACE_2 = "#1A212B"
SURFACE_3 = "#212A36"
BORDER = "#232B36"
BORDER_2 = "#2E3846"
TEXT = "#E9EFF8"
TEXT_2 = "#B7C2D3"
MUTED = "#78859A"
ORANGE = "#FF7A2F"
ORANGE_2 = "#FF9A5C"
BLUE = "#4C8DFF"
SKY = "#7CC7F5"
GREEN = "#3DDC97"
VIOLET = "#A78BFA"
RED = "#FF6B6B"
GRID = "#1F2631"
DIM_BAR = "#56637A"      # 多模型对比时未选中模型的排名条颜色


def qss() -> str:
    return f"""
QWidget {{
    background: transparent;
    color: {TEXT};
    font-family: "{FONT}";
    font-size: 12px;
}}
QWidget#root {{ background: {BG}; }}

QFrame#titlebar {{ background: {BG}; border-bottom: 1px solid {BORDER}; }}
QLabel#appname {{ color: {TEXT}; font-size: 14px; font-weight: 600; }}
QLabel#version {{
    color: {MUTED}; font-size: 10px; background: {SURFACE_2};
    border: 1px solid {BORDER}; border-radius: 6px; padding: 1px 7px;
}}
QFrame#livePill {{
    background: rgba(61, 220, 151, 0.10);
    border: 1px solid rgba(61, 220, 151, 0.22);
    border-radius: 12px;
}}
QFrame#livePill[paused="true"] {{
    background: rgba(255, 176, 66, 0.10);
    border: 1px solid rgba(255, 176, 66, 0.26);
}}
QLabel#liveText {{ color: {GREEN}; font-size: 11px; font-weight: 600; }}
QLabel#liveText[paused="true"] {{ color: #FFB042; }}

QPushButton#winbtn {{
    background: transparent; border: none; border-radius: 7px;
    color: {MUTED}; font-size: 13px; min-width: 30px; max-width: 30px;
    min-height: 28px; max-height: 28px;
}}
QPushButton#winbtn:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QPushButton#winclose:hover {{ background: #E5484D; color: #FFFFFF; }}

QFrame#card {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
}}
QFrame#cardflat {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px;
}}

QLabel#kpiLabel {{ color: {MUTED}; font-size: 11px; }}
QLabel#kpiSub {{ color: {MUTED}; font-size: 11px; }}
QLabel#cardTitle {{ color: {TEXT_2}; font-size: 12px; font-weight: 500; }}
QLabel#cardMeta {{ color: {MUTED}; font-size: 11px; }}
QLabel#hint {{ color: {MUTED}; font-size: 11px; }}
QLabel#status {{ color: {MUTED}; font-size: 11px; }}
QLabel#sectionTitle {{ color: {TEXT}; font-size: 13px; font-weight: 600; }}
QLabel#chip {{
    color: #8FB6FF; background: rgba(76, 141, 255, 0.14);
    border: 1px solid rgba(76, 141, 255, 0.24);
    border-radius: 6px; padding: 1px 8px; font-size: 10px;
}}
QPushButton#miniToggle {{
    color: #8FB6FF; background: rgba(76, 141, 255, 0.10);
    border: 1px solid rgba(76, 141, 255, 0.22);
    border-radius: 9px; padding: 0 7px; font-size: 10px;
}}
QPushButton#miniToggle:hover {{ background: rgba(76, 141, 255, 0.20); }}
QLabel#chipWarn {{
    color: #FFB042; background: rgba(255, 176, 66, 0.13);
    border: 1px solid rgba(255, 176, 66, 0.30);
    border-radius: 6px; padding: 1px 8px; font-size: 10px;
}}

QLineEdit {{
    background: {SURFACE_2}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 6px 10px; color: {TEXT};
    selection-background-color: #2D4A7A; font-size: 12px;
}}
QLineEdit:focus {{ border: 1px solid #3A4A63; }}

QComboBox {{
    background: {SURFACE_2}; border: 1px solid {BORDER};
    border-radius: 8px; padding: 5px 10px; color: {TEXT};
    font-size: 12px; min-height: 18px;
}}
QComboBox:hover {{ border: 1px solid {BORDER_2}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_2}; color: {TEXT}; border: 1px solid {BORDER_2};
    border-radius: 8px; padding: 4px; outline: none;
    selection-background-color: {SURFACE_3};
}}
QComboBox QAbstractItemView::item {{ padding: 6px 10px; border-radius: 6px; }}

QWidget#segwrap {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 9px;
}}
QPushButton#seg {{
    background: transparent; border: none; border-radius: 6px;
    color: {MUTED}; font-size: 11px; padding: 4px 11px;
}}
QPushButton#seg:hover {{ color: {TEXT}; }}
QPushButton#seg:checked {{
    background: {SURFACE_3}; color: {TEXT}; font-weight: 600;
}}

QPushButton {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px;
    color: {TEXT_2}; font-size: 12px; padding: 6px 14px;
}}
QPushButton:hover {{ background: {SURFACE_3}; color: {TEXT}; }}
QPushButton:pressed {{ background: #2B3646; }}
QPushButton#primary {{
    background: {ORANGE}; border: 1px solid {ORANGE}; color: #14181F;
    font-weight: 600;
}}
QPushButton#primary:hover {{ background: {ORANGE_2}; border-color: {ORANGE_2}; }}
QPushButton#ghost {{
    background: transparent; border: 1px solid transparent; color: {MUTED};
    padding: 5px 9px;
}}
QPushButton#ghost:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QPushButton#toggle {{
    background: transparent; border: 1px solid {BORDER}; color: {MUTED};
    border-radius: 8px; padding: 5px 11px; font-size: 11px;
}}
QPushButton#toggle:hover {{ color: {TEXT}; border-color: {BORDER_2}; }}
QPushButton#toggle:checked {{
    background: rgba(255, 122, 47, 0.14); border: 1px solid rgba(255, 122, 47, 0.38);
    color: {ORANGE_2};
}}

QPushButton#rangeBtn {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px;
    color: {TEXT_2}; font-size: 11px; padding: 4px 11px;
}}
QPushButton#rangeBtn:hover {{ border-color: {BORDER_2}; color: {TEXT}; background: {SURFACE_3}; }}
QPushButton#rangeBtn[custom="true"] {{
    background: rgba(255, 122, 47, 0.14); border: 1px solid rgba(255, 122, 47, 0.40);
    color: {ORANGE_2}; font-weight: 600;
}}
QFrame#rangePopupCard {{
    background: {SURFACE}; border: 1px solid {BORDER_2}; border-radius: 12px;
}}
QFrame#rangeSummaryBar {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 8px;
}}
QLabel#rangeTitle {{ color: {TEXT}; font-size: 13px; font-weight: 600; }}
QLabel#rangeSub {{ color: {MUTED}; font-size: 11px; }}
QLabel#rangeDate {{ color: {TEXT}; font-family: "{NUM}"; font-size: 12px; font-weight: 600; }}
QLabel#rangeArrow {{ color: {MUTED}; font-size: 12px; }}
QLabel#rangeDays {{ color: {ORANGE_2}; font-size: 11px; font-weight: 600; }}
QLabel#rangeHint {{ color: {MUTED}; font-size: 11px; }}
QLabel#rangeHint[selecting="true"] {{ color: {ORANGE_2}; }}
QPushButton#presetChip {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 7px;
    color: {TEXT_2}; font-size: 11px; padding: 3px 10px;
}}
QPushButton#presetChip:hover {{
    border-color: rgba(255, 122, 47, 0.45); color: {ORANGE_2};
    background: rgba(255, 122, 47, 0.10);
}}
QPushButton#ghostBtn {{
    background: transparent; border: 1px solid {BORDER}; color: {TEXT_2};
    border-radius: 8px; font-size: 12px; padding: 5px 16px;
}}
QPushButton#ghostBtn:hover {{ background: {SURFACE_2}; color: {TEXT}; }}
QPushButton#primary:disabled {{
    background: #4A3A30; border-color: #4A3A30; color: #8C8078;
}}

QFrame#heroCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1B2330, stop:0.55 {SURFACE}, stop:1 #241C17);
    border: 1px solid rgba(255, 122, 47, 0.45);
    border-radius: 12px;
}}
QLabel#heroTitle {{ color: {TEXT}; font-size: 15px; font-weight: 700; }}
QLabel#heroValue {{ color: {ORANGE_2}; font-family: "{NUM}"; font-size: 26px; font-weight: 700; }}
QLabel#heroSub {{ color: {MUTED}; font-size: 11px; }}
QFrame#awardCard {{
    background: #111720; border: 1px solid {BORDER}; border-radius: 12px;
}}
QLabel#awardLabel {{ color: {MUTED}; font-size: 11px; }}
QLabel#awardValue {{ color: {TEXT}; font-size: 19px; font-weight: 700; font-family: "{NUM}"; }}
QPushButton#modelChip {{
    background: {SURFACE_2}; border: 1px solid {BORDER}; color: {TEXT_2};
    border-radius: 10px; padding: 3px 10px; font-size: 11px;
}}
QPushButton#modelChip:hover {{ border-color: {BORDER_2}; color: {TEXT}; }}
QPushButton#modelChip:checked {{
    background: rgba(255, 122, 47, 0.16); border: 1px solid rgba(255, 122, 47, 0.55);
    color: {ORANGE_2}; font-weight: 600;
}}
QPushButton#entryBtn {{
    background: {SURFACE_2}; border: 1px solid rgba(255, 122, 47, 0.34); border-radius: 8px;
    color: {ORANGE_2}; font-size: 11px; padding: 4px 11px;
}}
QPushButton#entryBtn:hover {{ background: rgba(255, 122, 47, 0.14); border-color: rgba(255, 122, 47, 0.55); }}

QTableWidget {{
    background: transparent; border: none; gridline-color: transparent;
    font-size: 12px; color: {TEXT_2};
}}
QTableWidget::item {{ padding: 0px 6px; border: none; }}
QTableWidget::item:hover {{ background: {SURFACE_2}; }}
QTableWidget::item:selected {{ background: #26313F; color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: transparent; color: {MUTED}; border: none;
    border-bottom: 1px solid {BORDER}; padding: 0px 6px;
    font-size: 11px;
}}
QTableCornerButton::section {{ background: transparent; border: none; }}

QScrollBar:vertical {{
    background: transparent; width: 8px; margin: 2px 0px;
}}
QScrollBar::handle:vertical {{
    background: #303948; border-radius: 4px; min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{ background: #3C4757; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; }}
QScrollBar::handle:horizontal {{ background: #303948; border-radius: 4px; min-width: 28px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}

QMenu {{
    background: {SURFACE_2}; border: 1px solid {BORDER_2};
    border-radius: 10px; padding: 6px;
}}
QMenu::item {{
    padding: 7px 22px 7px 14px; border-radius: 6px; color: {TEXT_2};
    font-size: 12px;
}}
QMenu::item:selected {{ background: {SURFACE_3}; color: {TEXT}; }}
QToolTip {{
    background: {SURFACE_3}; color: {TEXT}; border: 1px solid {BORDER_2};
    padding: 5px 8px; border-radius: 6px;
}}
"""


# ---------------------------------------------------------------- 小工具
def font(family: str = FONT, size: int = 12, weight=QFont.Normal) -> QFont:
    f = QFont(family)
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


MODEL_SHORT = {"deepseek-v4.1-flash": "flash",
               "deepseek-v4-flash": "flash",
               "deepseek-flash": "flash",
               "deepseek-v4-pro": "v4-pro",
               "deepseek-v4-pro-qwen3.5-9b-mtp": "v4-pro-qwen3.5",
               "glm-5.3-flash": "GLM-5.3 Flash", "glm-5.3": "GLM-5.3",
               "glm-5.4": "GLM-5.4", "glm-5.3-flashx": "GLM-5.3 FlashX",
               "glm-5.3-flashx-legal": "GLM-5.3 FlashX-L",
               "kimi-k3.2-flash": "Kimi K3.2", "kimi-k3.1-pro": "Kimi K3.1 Pro",
               "kimi-k3.1-pro-highspeed": "Kimi K3.1 Pro HS", "kimi-k3": "Kimi K3",
               "minimax-m4": "MiniMax M4", "minimax-m4-highspeed": "MiniMax M4 HS",
               "minimax-m3.1-flash": "MiniMax M3.1 Flash",
               "hy4-flash": "Hy4 Flash", "hy4": "Hy4", "hy3": "Hy3",
               "hy4.1-flash": "Hy4.1 Flash（未定价）"}


def short_model(name: str) -> str:
    if not name:
        return "—"
    return MODEL_SHORT.get(name, name.replace("deepseek-", ""))


MODEL_FILTER_ALL = "全部模型"
COST_FIELDS = {"all": "cost", "wb": "cost_wb", "api": "cost_api"}
# 价格变化窗口多模型对比用的固定色序（与主界面橙色聚合线区分）
MODEL_PALETTE = [BLUE, VIOLET, GREEN, "#F2C14E", SKY, "#FF6B6B",
                 "#5AD1C8", "#E879F9", "#9BE15D", "#FFB86B"]
_RETIRED_UPDATERS: list = []
SCOPE_LABELS = {"all": "全部调用", "wb": "仅平台", "api": "自付 API"}
SCOPE_SHORT = {"all": "全部", "wb": "仅平台", "api": "自付 API"}
SCOPE_NEXT = {"all": "wb", "wb": "api", "api": "all"}

_MODEL_FLOAT_KEYS = {"cost", "cost_wb", "cost_api", "credit"}
_MODEL_SUM_KEYS = ("requests", "prompt", "hit", "miss", "output", "total",
                   "cost", "cost_wb", "cost_api", "tokens_wb", "tokens_api",
                   "tokens_local", "peak", "offpeak", "credit", "credit_recs",
                   "no_credit", "all_requests", "all_tokens", "estimated",
                   "priced_requests", "all_prompt", "all_hit", "all_miss",
                   "all_output", "all_peak", "all_offpeak")


def sum_model_buckets(mapping: dict, keys) -> dict:
    """按指定日期键汇总单模型桶；字段覆盖计费、三口径 tokens、积分与全量计数。"""
    out = {k: (0.0 if k in _MODEL_FLOAT_KEYS else 0) for k in _MODEL_SUM_KEYS}
    for key in keys:
        b = mapping.get(key)
        if not b:
            continue
        for k in _MODEL_SUM_KEYS:
            out[k] += b.get(k, 0)
    return out


def model_view_bucket(bucket: dict) -> dict:
    """把单模型留档桶转成「模型视图」显示桶。

    用量字段（请求/输入/命中/未命中/输出/总 Token/峰谷）取该模型全部记录（含未定价与本地部署），
    费用字段保持已计价口径（未定价不计费、本地部署 ¥0），并保留 priced_requests 供判断「未定价」。
    """
    if not bucket:
        return {}
    return {
        "requests": bucket.get("all_requests", 0),
        "prompt": bucket.get("all_prompt", 0),
        "hit": bucket.get("all_hit", 0),
        "miss": bucket.get("all_miss", 0),
        "output": bucket.get("all_output", 0),
        "total": bucket.get("all_tokens", 0),
        "cost": bucket.get("cost", 0.0),
        "cost_wb": bucket.get("cost_wb", 0.0),
        "cost_api": bucket.get("cost_api", 0.0),
        "tokens_wb": bucket.get("tokens_wb", 0),
        "tokens_api": bucket.get("tokens_api", 0),
        "tokens_local": bucket.get("tokens_local", 0),
        "peak": bucket.get("all_peak", 0),
        "offpeak": bucket.get("all_offpeak", 0),
        "credit": bucket.get("credit", 0.0),
        "credit_recs": bucket.get("credit_recs", 0),
        "no_credit": bucket.get("no_credit", 0),
        "all_requests": bucket.get("all_requests", 0),
        "all_tokens": bucket.get("all_tokens", 0),
        "priced_requests": bucket.get("requests", 0),
        "estimated": bucket.get("estimated", 0),
    }


def view_buckets(mapping: dict) -> dict:
    """把 {时间键: 单模型留档桶} 转成 {时间键: 显示桶}。"""
    return {k: model_view_bucket(b) for k, b in (mapping or {}).items() if b}


def model_overview(snap) -> list[dict]:
    """快照内全部规范模型的累计概览（不按区间），供模型下拉与价格窗口筹码使用。"""
    out = []
    for model, days in (getattr(snap, "model_daily_total", None) or {}).items():
        agg = sum_model_buckets(days, days.keys())
        out.append({"model": model, **agg})
    return out


def sub_model_stats_in_range(snap, model: str, sid: str, dates) -> list[dict]:
    """单模型视图下某会话的子 agent 明细（按模型留档与日期集合聚合）。"""
    by_sub = ((getattr(snap, "sub_model_daily", None) or {}).get(model) or {}).get(sid) or {}
    date_list = list(dates or [])
    if not by_sub or not date_list:
        return []
    lo, hi = min(date_list), max(date_list)
    known = {a["sid"]: a for a in (getattr(snap, "subagents", None) or {}).get(sid, [])}
    out = []
    for sub_id, days in by_sub.items():
        agg = {"requests": 0, "all_requests": 0, "total": 0, "all_tokens": 0,
               "cost": 0.0, "cost_wb": 0.0, "cost_api": 0.0,
               "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
               "credit": 0.0, "credit_records": 0, "no_credit_records": 0,
               "peak_requests": 0, "offpeak_requests": 0}
        models: Counter = Counter()
        all_models: Counter = Counter()
        model_tokens: Counter = Counter()
        for d, slot in days.items():
            if d < lo or d > hi:
                continue
            for k in ("requests", "all_requests", "total", "all_tokens",
                      "cost", "cost_wb", "cost_api", "tokens_wb", "tokens_api",
                      "tokens_local", "credit"):
                agg[k] += slot.get(k, 0)
            agg["peak_requests"] += slot.get("peak", 0)
            agg["offpeak_requests"] += slot.get("offpeak", 0)
            agg["credit_records"] += slot.get("credit_recs", 0)
            agg["no_credit_records"] += slot.get("no_credit", 0)
            for m, n in (slot.get("models") or {}).items():
                models[m] += n
            for m, n in (slot.get("all_models") or {}).items():
                all_models[m] += n
            for m, n in (slot.get("model_tokens") or {}).items():
                model_tokens[m] += n
        if not agg["all_requests"]:
            continue
        base = known.get(sub_id, {})
        row = dict(base)
        row.update(agg)
        # 模型视图展示全部记录口径：未定价/本地用量也显示真实请求与 Token，费用仍按已计价字段
        row["priced_requests"] = agg["requests"]
        row["requests"] = agg["all_requests"]
        row["total"] = agg["all_tokens"]
        row.update({"sid": sub_id, "title": base.get("title") or sub_id,
                    "models": models, "all_models": all_models,
                    "model_tokens": model_tokens})
        out.append(row)
    return out


def model_info(row: dict) -> tuple[str, list, list]:
    """返回 (主模型, 未定价模型列表, 全部模型按请求数排序)。"""
    counts = row.get("all_models") or {}
    items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if not items and row.get("models"):
        items = row["models"].most_common()
    primary = items[0][0] if items else ""
    unpriced = row.get("unpriced") or {}
    others = [(m, n) for m, n in items if m in unpriced]
    return primary, others, items


def model_tooltip(row: dict) -> str:
    _, _, items = model_info(row)
    tokens = row.get("model_tokens") or {}
    unpriced = row.get("unpriced") or {}
    if not items:
        return "未知模型"
    lines = []
    for m, n in items:
        tok = tokens.get(m, 0)
        tail = "（未定价，仅标注）" if m in unpriced else ""
        lines.append(f"{m} · {n:,} 次 · {fmt_tokens(tok)} tokens{tail}")
    return "\n".join(lines)


def subs_on_dates(subs: list, dates: set) -> list:
    """保留与给定日期集合有交集的子 agent（按各自起止时间判断）。"""
    out = []
    for a in subs:
        ts = a.get("first_ts")
        if ts is None:
            continue
        d0 = datetime.fromtimestamp(ts / 1000, core.CN_TZ).date().isoformat()
        ts2 = a.get("last_ts") or ts
        d1 = datetime.fromtimestamp(ts2 / 1000, core.CN_TZ).date().isoformat()
        if any(d0 <= d <= d1 for d in dates):
            out.append(a)
    return out


def sum_credits(mapping: dict, keys) -> tuple[float, int, int]:
    """返回 (积分, 有记录条数, 无记录条数)。"""
    total = 0.0
    recs = missing = 0
    for k in keys:
        slot = mapping.get(k)
        if not slot:
            continue
        total += float(slot.get("credit") or 0.0)
        recs += int(slot.get("credit_recs") or 0)
        missing += int(slot.get("no_credit") or 0)
    return total, recs, missing


def sum_all_models(mapping: dict, keys) -> tuple[dict, dict]:
    """把按日/小时留档里的模型计数汇总成 (counts, tokens)。"""
    counts: dict[str, int] = {}
    toks: dict[str, int] = {}
    for k in keys:
        slot = mapping.get(k)
        if not slot:
            continue
        for m, pair in (slot.get("models") or {}).items():
            counts[m] = counts.get(m, 0) + int(pair[0])
            toks[m] = toks.get(m, 0) + int(pair[1])
    return counts, toks


def fmt_int(n) -> str:
    return f"{int(n):,}"


def fmt_money(v: float, decimals: int = 2) -> str:
    return f"¥{v:,.{decimals}f}"


def fmt_tokens(n) -> str:
    n = int(n)
    if n >= 1_000_000_000:
        return f"{n / 1e9:.2f}B"
    if n >= 1_000_000:
        return f"{n / 1e6:.2f}M"
    if n >= 1_000:
        return f"{n / 1e3:.1f}K"
    return str(n)


def axis_num(v: float) -> str:
    if v <= 0:
        return "0"
    if v >= 1e9:
        return f"{v / 1e9:.1f}B"
    if v >= 1e6:
        return f"{v / 1e6:.0f}M"
    if v >= 1e4:
        return f"{v / 1e3:.0f}K"
    if v >= 1:
        return f"{v:.0f}" if v >= 10 else f"{v:.1f}"
    return f"{v:.2f}"


def axis_scale(vmax: float, n: int = 2):
    """返回 (轴顶, 步长)，保证中间刻度也是整数好看的值。"""
    step = nice_ceil(max(vmax, 1e-9) / n)
    return step * n, step


def axis_fmt_for(top: float):
    """同一张图的所有 Y 轴刻度使用一致的小数位。"""
    if top >= 1000:
        return axis_num
    if top >= 10:
        return lambda v: "0" if v <= 0 else f"{v:.0f}"
    if top >= 1:
        return lambda v: "0" if v <= 0 else f"{v:.1f}"
    return lambda v: "0" if v <= 0 else f"{v:.2f}"


def nice_ceil(v: float) -> float:
    """把最大值抬到 1/1.5/2/2.5/3/4/5/6/8 ×10^n 的"好看"刻度。"""
    if v <= 0:
        return 1.0
    exp = math.floor(math.log10(v))
    base = 10.0 ** exp
    n = v / base
    for step in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 10):
        if n <= step + 1e-9:
            return step * base
    return 10 * base


def sum_buckets(mapping: dict, keys) -> dict:
    out = {"requests": 0, "prompt": 0, "hit": 0, "miss": 0, "output": 0,
           "total": 0, "cost": 0.0, "cost_wb": 0.0, "cost_api": 0.0,
           "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
           "peak": 0, "offpeak": 0,
           "credit": 0.0, "credit_recs": 0, "no_credit": 0}
    for k in keys:
        b = mapping.get(k)
        if not b:
            continue
        for key in out:
            out[key] += b.get(key, 0)
    return out


# ---------------------------------------------------------------- 日期范围
MIN_RANGE_DATE = date(2000, 1, 1)
RANGES = [("today", "今天"), ("7d", "近 7 天"), ("30d", "近 30 天"), ("all", "全部")]


def month_first(d: date) -> date:
    return date(d.year, d.month, 1)


def add_months(d: date, delta: int) -> date:
    m = d.year * 12 + (d.month - 1) + delta
    return date(m // 12, m % 12 + 1, 1)


def day_span(start: date, end: date) -> list[str]:
    """含首尾的自然日列表（北京时间日期字符串）；起止颠倒时自动交换。"""
    if end < start:
        start, end = end, start
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def compact_span(start: date, end: date) -> str:
    """KPI/表头里用的紧凑日期跨度；跨年时补全年份。"""
    if start == end:
        return start.isoformat()
    if start.year == end.year:
        return f"{start:%m/%d}–{end:%m/%d}"
    return f"{start:%Y/%m/%d}–{end:%Y/%m/%d}"


def preset_bounds(today: date, key: str, earliest: date | None = None) -> tuple[date, date]:
    """预设时间维度对应的起止日期（均为含端点）。"""
    if key == "today":
        return today, today
    if key == "7d":
        return today - timedelta(days=6), today
    if key == "30d":
        return today - timedelta(days=29), today
    start = earliest or today
    return (start if start <= today else today), today


def clamp_range(start: date, end: date, today: date,
                min_date: date = MIN_RANGE_DATE) -> tuple[date, date]:
    """把任意起止日期收进 [min_date, today]，并保证 start <= end。"""
    s = min(max(start, min_date), today)
    e = min(max(end, min_date), today)
    if s > e:
        s, e = e, s
    return s, e


def single_day_iso(range_key: str, custom_start: date | None, custom_end: date | None,
                   today_iso: str) -> str:
    """当前时间维度是否聚焦一个自然日：今天预设或自定义单日。

    是则返回该日 YYYY-MM-DD（分时图与分时明细的日期），否则返回空串。
    """
    if range_key == "today":
        return today_iso
    if (range_key == "custom" and custom_start is not None and custom_end is not None
            and custom_start == custom_end):
        return custom_start.isoformat()
    return ""


def hourly_view(snap, day: str):
    """取某个自然日的分时映射：(全局小时桶, sid->小时桶, sid->全模型小时桶)。

    新快照直接读按日留档；只有旧字段的旧快照在取今天时回退到当日视图。
    """
    legacy_today = day == getattr(snap, "today", "")
    total_by_day = getattr(snap, "hourly_total_by_day", None)
    if total_by_day:
        total = total_by_day.get(day, {})
    elif legacy_today:
        total = getattr(snap, "hourly_total", None) or {}
    else:
        total = {}

    sess_by_day = getattr(snap, "hourly_by_session_day", None)
    if sess_by_day:
        by_sid = {sid: days[day] for sid, days in sess_by_day.items() if day in days}
    elif legacy_today:
        by_sid = dict(getattr(snap, "hourly_by_session", None) or {})
    else:
        by_sid = {}

    all_by_day = getattr(snap, "all_hourly_by_session_day", None)
    if all_by_day:
        all_by_sid = {sid: days[day] for sid, days in all_by_day.items() if day in days}
    elif legacy_today:
        all_by_sid = dict(getattr(snap, "all_hourly_by_session", None) or {})
    else:
        all_by_sid = {}
    return total, by_sid, all_by_sid


CHART_MAX_POINTS = 120
CHART_UNIT_TEXT = {"hour": "按小时", "day": "按天", "week": "按周",
                   "month": "按月", "year": "按年"}


def bucket_keys(mapping: dict, keys, hourly: bool):
    """只挑出映射里实际存在的桶键；长区间下避免按 天数×会话数 空转。"""
    if hourly or not keys:
        return keys
    lo, hi = str(keys[0]), str(keys[-1])
    return [k for k in mapping if lo <= k <= hi]


def group_series(keys, hourly: bool, day_iso: str = ""):
    """把时间键分成图表点：跨度大时自动按周/月/年聚合，点数封顶约 120。

    返回 (unit, [(label, tip, [keys...]), ...])。
    """
    if hourly:
        return "hour", [(f"{k:02d}:00", f"{day_iso} {k:02d}:00", [k]) for k in keys]
    ks = [str(k) for k in keys]
    n = len(ks)
    if n <= CHART_MAX_POINTS:
        multi_year = len({k[:4] for k in ks}) > 1
        out = []
        for k in ks:
            label = (f"{k[2:4]}/{k[5:7]}/{k[8:10]}" if multi_year
                     else f"{k[5:7]}/{k[8:10]}")
            out.append((label, k, [k]))
        return "day", out
    if n <= CHART_MAX_POINTS * 7:  # 约 120 周以内：按 7 天一组
        multi_year = len({k[:4] for k in ks}) > 1
        out = []
        for i in range(0, n, 7):
            chunk = ks[i:i + 7]
            first, last = chunk[0], chunk[-1]
            label = (f"{first[2:4]}/{first[5:7]}/{first[8:10]}" if multi_year
                     else f"{first[5:7]}/{first[8:10]}")
            tip = first if first == last else f"{first} ~ {last}"
            out.append((label, tip, chunk))
        return "week", out
    months: dict[str, list[str]] = {}
    for k in ks:
        months.setdefault(k[:7], []).append(k)
    if len(months) <= CHART_MAX_POINTS:
        multi_year = len({m[:4] for m in months}) > 1
        out = []
        for ym, chunk in months.items():
            label = f"{ym[2:4]}/{ym[5:7]}" if multi_year else f"{int(ym[5:7])}月"
            out.append((label, f"{ym}（{len(chunk)} 天）", chunk))
        return "month", out
    years: dict[str, list[str]] = {}
    for k in ks:
        years.setdefault(k[:4], []).append(k)
    return "year", [(y, f"{y} 年（{len(chunk)} 天）", chunk) for y, chunk in years.items()]


def unit_span_text(unit: str, nkeys: int, ngroups: int) -> str:
    if unit == "day":
        return f"{nkeys} 天"
    if unit == "week":
        return f"{ngroups} 周（{nkeys} 天）"
    if unit == "month":
        return f"{ngroups} 个月（{nkeys} 天）"
    if unit == "year":
        return f"{ngroups} 年（{nkeys} 天）"
    return ""


def build_points(buckets: dict, keys, hourly: bool, day_iso: str, value_fn,
                 credit_note: bool = False):
    """按分组汇总桶值成图表点；返回 (points, unit, ngroups)。"""
    unit, groups = group_series(keys, hourly, day_iso)
    out = []
    for label, tip, gkeys in groups:
        v = 0.0
        no_credit = 0
        for k in gkeys:
            b = buckets.get(k)
            if not b:
                continue
            v += float(value_fn(b) or 0.0)
            if credit_note:
                no_credit += int(b.get("no_credit") or 0)
        if credit_note and no_credit:
            tip += f" · {no_credit} 条无积分记录"
        out.append({"label": label, "tip": tip, "value": v})
    return out, unit, len(groups)


def sub_stats_in_range(snap, sid: str, dates) -> list[dict]:
    """把某个会话的子 agent 用量按指定日期集合聚合。

    返回结构与 Snapshot.subagents 中的子 agent 统计一致，可直接供表格与汇总使用；
    调用方传入连续日期区间；没有按日留档的旧快照退回按起止时间判断的完整统计。
    """
    subs = snap.subagents.get(sid, [])
    date_list = list(dates or [])
    if not subs or not date_list:
        return []
    day_map = (getattr(snap, "sub_daily", None) or {}).get(sid)
    if not day_map:
        return subs_on_dates(subs, set(date_list))
    lo, hi = min(date_list), max(date_list)
    out = []
    for a in subs:
        days = day_map.get(a["sid"], {})
        agg = {"requests": 0, "all_requests": 0, "total": 0, "all_tokens": 0,
               "cost": 0.0, "cost_wb": 0.0, "cost_api": 0.0,
               "tokens_wb": 0, "tokens_api": 0, "tokens_local": 0,
               "credit": 0.0, "credit_records": 0, "no_credit_records": 0,
               "peak_requests": 0, "offpeak_requests": 0}
        models: Counter = Counter()
        all_models: Counter = Counter()
        model_tokens: Counter = Counter()
        for d, slot in days.items():
            if d < lo or d > hi:
                continue
            agg["requests"] += slot.get("requests", 0)
            agg["all_requests"] += slot.get("all_requests", 0)
            agg["total"] += slot.get("total", 0)
            agg["all_tokens"] += slot.get("all_tokens", 0)
            agg["cost"] += slot.get("cost", 0.0)
            agg["cost_wb"] += slot.get("cost_wb", 0.0)
            agg["cost_api"] += slot.get("cost_api", 0.0)
            agg["tokens_wb"] += slot.get("tokens_wb", 0)
            agg["tokens_api"] += slot.get("tokens_api", 0)
            agg["tokens_local"] += slot.get("tokens_local", 0)
            agg["credit"] += slot.get("credit", 0.0)
            agg["credit_records"] += slot.get("credit_recs", 0)
            agg["no_credit_records"] += slot.get("no_credit", 0)
            agg["peak_requests"] += slot.get("peak", 0)
            agg["offpeak_requests"] += slot.get("offpeak", 0)
            for m, n in (slot.get("models") or {}).items():
                models[m] += n
            for m, n in (slot.get("all_models") or {}).items():
                all_models[m] += n
            for m, n in (slot.get("model_tokens") or {}).items():
                model_tokens[m] += n
        if not agg["all_requests"]:
            continue
        row = dict(a)
        row.update(agg)
        row["models"] = models
        row["all_models"] = all_models
        row["model_tokens"] = model_tokens
        out.append(row)
    return out


def resource(name: str) -> Path:
    """定位随包资源；PyInstaller 解包目录优先，源码运行时相对仓库根目录。"""
    base = getattr(sys, "_MEIPASS", None)
    return (Path(base) if base else Path(__file__).resolve().parent) / name


# ---------------------------------------------------------------- 基础控件
class ElidedLabel(QLabel):
    """自绘省略号标签，避免长标题把布局撑破。"""

    def __init__(self, text: str = "", color: str = TEXT, size: int = 13,
                 weight=QFont.DemiBold, parent=None):
        super().__init__(text, parent)
        self._full = text
        self._color = color
        self._size = size
        self._weight = weight
        self.setFont(font(FONT, size, weight))
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def setText(self, text: str):  # noqa: N802 (Qt 命名)
        self._full = text or ""
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(font(FONT, self._size, self._weight))
        p.setPen(QColor(self._color))
        fm = QFontMetrics(font(FONT, self._size, self._weight))
        text = fm.elidedText(self._full, Qt.ElideRight, max(10, self.width()))
        p.drawText(self.rect(), int(self.alignment()), text)
        p.end()


class PulseDot(QWidget):
    """实时刷新的呼吸点。"""

    def __init__(self, color: str = GREEN, size: int = 14, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._phase = 0.0
        self._on = True
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def set_color(self, color: str):
        self._color = QColor(color)
        self.update()

    def set_active(self, on: bool):
        self._on = on
        self.update()

    def _tick(self):
        if not self._on:
            return
        self._phase = (self._phase + 0.045) % 1.0
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.width() / 2, self.height() / 2
        if self._on:
            halo = QColor(self._color)
            halo.setAlphaF(max(0.0, 0.32 * (1 - self._phase)))
            p.setBrush(halo)
            p.setPen(Qt.NoPen)
            r = 2.6 + 3.4 * self._phase
            p.drawEllipse(QPointF(cx, cy), r, r)
        c = QColor(self._color) if self._on else QColor(MUTED)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(cx, cy), 2.8, 2.8)
        p.end()


class KpiCard(QFrame):
    """指标卡：标题 + 大数字（带单位）+ 说明行。"""

    def __init__(self, label: str, accent: str, compact: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self._compact = compact
        self.setFixedHeight(94 if compact else 112)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12 if compact else 14, 16, 11 if compact else 13)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(7)
        dot = QWidget()
        dot.setFixedSize(6, 6)
        dot.setStyleSheet(f"background:{accent}; border-radius:3px;")
        top.addWidget(dot)
        lab = QLabel(label)
        lab.setObjectName("kpiLabel")
        top.addWidget(lab)
        top.addStretch(1)
        self._top = top
        lay.addLayout(top)

        self.value = QLabel("--")
        self.value.setTextFormat(Qt.RichText)
        lay.addWidget(self.value)

        self.sub = ElidedLabel("", MUTED, 11, QFont.Normal)
        lay.addWidget(self.sub)
        lay.addStretch(1)

    def add_accessory(self, widget):
        """在标题行右侧挂一个小组件（如口径开关）。"""
        self._top.addWidget(widget)

    def set_value(self, main: str, unit: str = "", sub: str = ""):
        self.sub.setToolTip(sub)
        size = 21 if self._compact else 27
        self.value.setText(
            f'<span style="font-family:\'{NUM}\'; font-size:{size}px;'
            f' font-weight:700; color:{TEXT};">{main}</span>'
            f'<span style="font-family:\'{FONT}\'; font-size:11px; color:{MUTED};">'
            f'&nbsp;&nbsp;{unit}</span>'
        )
        self.sub.setText(sub)


class EfficiencyCard(QFrame):
    """每 100 积分换到的 token 与平台金额，两行并排展示。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setFixedHeight(112)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 10)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(7)
        dot = QWidget()
        dot.setFixedSize(6, 6)
        dot.setStyleSheet(f"background:{VIOLET}; border-radius:3px;")
        top.addWidget(dot)
        lab = QLabel("每 100 积分")
        lab.setObjectName("kpiLabel")
        top.addWidget(lab)
        top.addStretch(1)
        lay.addLayout(top)

        r1 = QHBoxLayout()
        r1.setSpacing(5)
        self.tok = QLabel("--")
        self.tok.setStyleSheet(
            f"color:{SKY}; font-family:'{NUM}'; font-size:19px; font-weight:700;")
        r1.addWidget(self.tok)
        u1 = QLabel("tokens")
        u1.setObjectName("kpiSub")
        r1.addWidget(u1)
        r1.addStretch(1)
        lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(5)
        self.money = QLabel("--")
        self.money.setStyleSheet(
            f"color:{ORANGE_2}; font-family:'{NUM}'; font-size:15px; font-weight:600;")
        r2.addWidget(self.money)
        u2 = QLabel("平台金额")
        u2.setObjectName("kpiSub")
        r2.addWidget(u2)
        r2.addStretch(1)
        lay.addLayout(r2)
        lay.addStretch(1)

    def set_values(self, tokens_per_100, money_per_100):
        """tokens 或平台金额任一可为 None（如未定价模型只有 tokens、没有平台折算金额）。"""
        if tokens_per_100 is None and money_per_100 is None:
            self.tok.setText("—")
            self.money.setText("—")
            self.setToolTip("当前范围没有可对应的积分")
            return
        self.tok.setText(fmt_tokens(tokens_per_100) if tokens_per_100 is not None else "—")
        self.money.setText(fmt_money(money_per_100) if money_per_100 is not None else "—")
        tok_txt = fmt_tokens(tokens_per_100) if tokens_per_100 is not None else "—"
        if money_per_100 is None:
            tip = f"每 100 积分对应 {tok_txt} tokens；该模型未定价或没有平台折算金额"
        else:
            tip = (f"每 100 积分对应 {tok_txt} tokens，"
                   f"平台金额 {fmt_money(money_per_100)}")
        self.setToolTip(tip)


class Segmented(QWidget):
    """分段选择器（今天 / 近 7 天 / 近 30 天 / 全部）。"""

    changed = Signal(str)

    def __init__(self, options, current: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("segwrap")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._keys = []
        self._buttons = []
        current = current or options[0][0]
        keys = [k for k, _ in options]
        for key, label in options:
            btn = QPushButton(label)
            btn.setObjectName("seg")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setChecked(key == current)
            btn.clicked.connect(lambda _=False, k=key: self._on_click(k))
            self._group.addButton(btn)
            lay.addWidget(btn)
            self._keys.append(key)
            self._buttons.append(btn)
        if current not in keys:
            self.clear()

    def _on_click(self, key: str):
        self.changed.emit(key)

    def set_value(self, key: str):
        for i, k in enumerate(self._keys):
            if k == key:
                self._group.buttons()[i].setChecked(True)
                return
        self.clear()

    def clear(self):
        """取消所有选中项（自定义日期范围生效时用）。"""
        self._group.setExclusive(False)
        for btn in self._group.buttons():
            btn.setChecked(False)
        self._group.setExclusive(True)

    def set_label(self, key: str, text: str):
        for i, k in enumerate(self._keys):
            if k == key:
                self._group.buttons()[i].setText(text)


class ChevronCombo(QComboBox):
    """自绘箭头的下拉框，避免深色主题下箭头不可见。"""

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.addItems(items)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(30)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(MUTED), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        cx = self.width() - 15
        cy = self.height() / 2 - 1
        p.drawLine(QPointF(cx - 4, cy - 2), QPointF(cx, cy + 2.5))
        p.drawLine(QPointF(cx, cy + 2.5), QPointF(cx + 4, cy - 2))
        p.end()


class FlowLayout(QLayout):
    """自动换行的横向布局（价格变化窗口的模型对比筹码用）。"""

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):  # noqa: N802 (Qt 命名)
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):  # noqa: N802
        item = self._items.pop(index) if 0 <= index < len(self._items) else None
        if item is not None:
            self.invalidate()
        return item

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):  # noqa: N802
        return self.minimumSize()

    def minimumSize(self):  # noqa: N802
        size = QSize(0, 0)
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        x, y, line_h = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x > rect.x() and x + hint.width() > rect.right() + 1:
                x = rect.x()
                y += line_h + self._spacing
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class FlowHost(QWidget):
    """承载 FlowLayout 的容器：把高度交给布局按宽度自动换行计算。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.flow = FlowLayout(self, spacing=6)

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        return self.flow.heightForWidth(width)


# ---------------------------------------------------------------- 日期范围选择
def _calendar_icon(color: str, size: int = 14) -> QIcon:
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 1.25))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(1.3, 2.7, 11.4, 9.9), 2.2, 2.2)
    p.drawLine(QPointF(1.3, 5.8), QPointF(12.7, 5.8))
    p.drawLine(QPointF(4.5, 1.4), QPointF(4.5, 3.7))
    p.drawLine(QPointF(9.5, 1.4), QPointF(9.5, 3.7))
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    for x in (4.6, 9.4):
        p.drawEllipse(QPointF(x, 8.6), 0.9, 0.9)
    p.end()
    return QIcon(pm)


class DateRangeButton(QPushButton):
    """工具栏上的日期范围按钮；自定义范围生效时高亮并显示起止日期。"""

    def __init__(self, parent=None):
        super().__init__("日期范围", parent)
        self.setObjectName("rangeBtn")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(30)
        self.setIconSize(QSize(14, 14))
        self._custom = False
        self._sync_icon()

    def set_state(self, text: str, custom: bool):
        self._custom = bool(custom)
        self.setText(text)
        self.setProperty("custom", self._custom)
        self._sync_icon()
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def _sync_icon(self):
        self.setIcon(_calendar_icon(ORANGE_2 if self._custom else TEXT_2))


class CalendarMonth(QWidget):
    """自绘单月日历，支持闭区间高亮与悬停预览。"""

    HEADER_H = 30
    WEEK_H = 22
    CELL_W = 36
    CELL_H = 31
    ROWS = 6

    picked = Signal(object)
    navigated = Signal(int)

    def __init__(self, popup, parent=None):
        super().__init__(parent or popup)
        self.popup = popup
        self.year = 2000
        self.month = 1
        self.start: date | None = None
        self.end: date | None = None
        self.hover: date | None = None
        self.anchor: date | None = None
        self.selecting = False
        self.today = date.today()
        self.min_date = MIN_RANGE_DATE
        self.can_prev = False
        self.can_next = False
        self._hover_arrow = 0
        self._prev_rect = QRectF(2, 2, 26, self.HEADER_H - 4)
        self._next_rect = QRectF(self.CELL_W * 7 - 28, 2, 26, self.HEADER_H - 4)
        self.setFixedSize(self.CELL_W * 7, self.HEADER_H + self.WEEK_H + self.CELL_H * self.ROWS)
        self.setMouseTracking(True)

    def set_state(self, *, year: int, month: int, start, end, hover, anchor,
                  selecting: bool, today: date, min_date: date,
                  can_prev: bool, can_next: bool):
        self.year, self.month = year, month
        self.start, self.end = start, end
        self.hover, self.anchor = hover, anchor
        self.selecting = selecting
        self.today, self.min_date = today, min_date
        self.can_prev, self.can_next = can_prev, can_next
        self.update()

    def day_at(self, pos: QPointF) -> date | None:
        grid_top = self.HEADER_H + self.WEEK_H
        if pos.y() < grid_top or pos.x() < 0 or pos.y() >= self.height():
            return None
        col = int(pos.x() // self.CELL_W)
        row = int((pos.y() - grid_top) // self.CELL_H)
        if not (0 <= col < 7 and 0 <= row < self.ROWS):
            return None
        first_wd, ndays = calendar.monthrange(self.year, self.month)
        day_num = row * 7 + col - first_wd + 1
        if not (1 <= day_num <= ndays):
            return None
        d = date(self.year, self.month, day_num)
        if d < self.min_date or d > self.today:
            return None
        return d

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        if self.can_prev and self._prev_rect.contains(pos):
            self.navigated.emit(-1)
            return
        if self.can_next and self._next_rect.contains(pos):
            self.navigated.emit(1)
            return
        d = self.day_at(pos)
        if d is not None:
            self.picked.emit(d)

    def mouseMoveEvent(self, event):
        pos = event.position()
        arrow = 0
        if self.can_prev and self._prev_rect.contains(pos):
            arrow = -1
        elif self.can_next and self._next_rect.contains(pos):
            arrow = 1
        if arrow != self._hover_arrow:
            self._hover_arrow = arrow
            self.update()
        d = self.day_at(pos)
        self.setCursor(Qt.PointingHandCursor if (arrow or d is not None) else Qt.ArrowCursor)
        self.popup.set_hover(d)

    def leaveEvent(self, event):
        if self._hover_arrow:
            self._hover_arrow = 0
            self.update()
        self.popup.set_hover(None)

    def _draw_arrow(self, p: QPainter, x: float, enabled: bool, left: bool):
        cx, cy = x + 13, self.HEADER_H / 2
        color = TEXT_2 if enabled else "#3A4453"
        p.setPen(QPen(QColor(color), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        dx = -4 if left else 4
        p.drawLine(QPointF(cx - dx, cy - 4), QPointF(cx + dx, cy))
        p.drawLine(QPointF(cx + dx, cy), QPointF(cx - dx, cy + 4))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w = self.width()
        p.setFont(font(FONT, 12, QFont.DemiBold))
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(0, 0, w, self.HEADER_H), int(Qt.AlignCenter),
                   f"{self.year} 年 {self.month} 月")
        if self._hover_arrow:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(SURFACE_2))
            p.drawRoundedRect(self._prev_rect if self._hover_arrow < 0 else self._next_rect, 6, 6)
        self._draw_arrow(p, self._prev_rect.left(), self.can_prev, True)
        self._draw_arrow(p, self._next_rect.left(), self.can_next, False)
        p.setFont(font(FONT, 10))
        p.setPen(QColor(MUTED))
        for i, wd in enumerate(("一", "二", "三", "四", "五", "六", "日")):
            p.drawText(QRectF(i * self.CELL_W, self.HEADER_H, self.CELL_W, self.WEEK_H),
                       int(Qt.AlignCenter), wd)

        first_wd, ndays = calendar.monthrange(self.year, self.month)
        grid_top = self.HEADER_H + self.WEEK_H
        s, e = self.start, self.end
        if self.selecting and self.anchor is not None:
            h = self.hover or self.anchor
            s, e = (self.anchor, h) if self.anchor <= h else (h, self.anchor)
        box = 26.0
        # 先按行画连续区间底色带，跨周时每段各自圆角
        if s is not None and e is not None:
            band = QColor(ORANGE)
            band.setAlpha(42)
            p.setPen(Qt.NoPen)
            p.setBrush(band)
            for row in range(self.ROWS):
                cols = []
                for col in range(7):
                    day_num = row * 7 + col - first_wd + 1
                    if 1 <= day_num <= ndays:
                        d = date(self.year, self.month, day_num)
                        if s <= d <= e and self.min_date <= d <= self.today:
                            cols.append(col)
                if not cols:
                    continue
                c0, c1 = cols[0], cols[-1]
                first_d = date(self.year, self.month, c0 - first_wd + row * 7 + 1)
                last_d = date(self.year, self.month, c1 - first_wd + row * 7 + 1)
                left = (c0 * self.CELL_W + self.CELL_W / 2) if first_d == s else c0 * self.CELL_W
                right = (c1 * self.CELL_W + self.CELL_W / 2) if last_d == e else (c1 + 1) * self.CELL_W
                if right - left > 2:
                    y = grid_top + row * self.CELL_H + (self.CELL_H - box) / 2
                    p.drawRoundedRect(QRectF(left, y, right - left, box), 8, 8)
                    # 换行续接或延续到相邻格的一侧保持直角，避免出现断开的胶囊端
                    if right - left > 16:
                        if first_d != s:
                            p.fillRect(QRectF(left, y, 8, box), band)
                        if last_d != e:
                            p.fillRect(QRectF(right - 8, y, 8, box), band)
        for day_num in range(1, ndays + 1):
            idx = first_wd + day_num - 1
            row, col = divmod(idx, 7)
            d = date(self.year, self.month, day_num)
            cx = col * self.CELL_W + self.CELL_W / 2
            cy = grid_top + row * self.CELL_H + self.CELL_H / 2
            disabled = d < self.min_date or d > self.today
            in_range = s is not None and e is not None and s <= d <= e and not disabled
            is_start = in_range and d == s
            is_end = in_range and d == e

            if d == self.hover and not disabled and not is_start and not is_end:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(SURFACE_3))
                p.drawRoundedRect(QRectF(cx - box / 2, cy - box / 2, box, box), 8, 8)
            if d == self.today and not is_start and not is_end and not disabled:
                p.setPen(QPen(QColor(ORANGE_2), 1.2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(cx - box / 2 + 0.5, cy - box / 2 + 0.5,
                                         box - 1, box - 1), 8, 8)
            if is_start or is_end:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(ORANGE))
                p.drawRoundedRect(QRectF(cx - box / 2, cy - box / 2, box, box), 8, 8)
            if disabled:
                color = QColor("#465164")
            elif is_start or is_end:
                color = QColor("#14181F")
            elif in_range:
                color = QColor(ORANGE_2)
            elif d == self.today:
                color = QColor(TEXT)
            else:
                color = QColor(TEXT_2)
            p.setFont(font(NUM, 11, QFont.DemiBold if (is_start or is_end) else QFont.Normal))
            p.setPen(color)
            p.drawText(QRectF(col * self.CELL_W, cy - 11, self.CELL_W, 22),
                       int(Qt.AlignCenter), str(day_num))
        p.end()


class DateRangePopup(QFrame):
    """自定义日期范围弹层：双月日历 + 快捷跨度 + 闭区间摘要。"""

    applied = Signal(object, object)
    closed = Signal()

    def __init__(self, parent, today: date, start: date, end: date,
                 min_date: date = MIN_RANGE_DATE):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.min_date = min(min_date, today)
        self.today = today
        self.start, self.end = clamp_range(start or today, end or today, today, self.min_date)
        self.anchor: date | None = None
        self.hover: date | None = None
        self.selecting = False
        self.max_left = max(month_first(self.min_date), add_months(month_first(today), -1))
        self.left_month = self._initial_month(self.start, self.end)
        self._build_ui()
        self._sync_all()

    def _initial_month(self, s: date, e: date) -> date:
        sm, em = month_first(s), month_first(e)
        months = (em.year - sm.year) * 12 + (em.month - sm.month)
        left = sm if months == 1 else add_months(em, -1)
        return min(max(left, month_first(self.min_date)), self.max_left)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        card = QFrame()
        card.setObjectName("rangePopupCard")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("选择日期范围")
        title.setObjectName("rangeTitle")
        head.addWidget(title)
        sub = QLabel("按自然日 · 含首尾 · 北京时间")
        sub.setObjectName("rangeSub")
        head.addWidget(sub)
        head.addStretch(1)
        lay.addLayout(head)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        for key, text in (("14d", "近 14 天"), ("month", "本月"),
                          ("last_month", "上月"), ("year", "今年")):
            btn = QPushButton(text)
            btn.setObjectName("presetChip")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._apply_preset(k))
            chips.addWidget(btn)
        chips.addStretch(1)
        lay.addLayout(chips)

        cal_row = QHBoxLayout()
        cal_row.setSpacing(14)
        self.left_cal = CalendarMonth(self)
        self.right_cal = CalendarMonth(self)
        for cal in (self.left_cal, self.right_cal):
            cal.picked.connect(self.pick_date)
            cal.navigated.connect(self._shift)
            cal_row.addWidget(cal)
        lay.addLayout(cal_row)

        bar = QFrame()
        bar.setObjectName("rangeSummaryBar")
        sl = QHBoxLayout(bar)
        sl.setContentsMargins(12, 7, 12, 7)
        sl.setSpacing(8)
        for label, attr in (("开始", "start_lab"), ("→", None), ("结束", "end_lab")):
            if attr is None:
                arrow = QLabel(label)
                arrow.setObjectName("rangeArrow")
                sl.addWidget(arrow)
                continue
            lab = QLabel(label)
            lab.setObjectName("rangeSub")
            sl.addWidget(lab)
            val = QLabel("—")
            val.setObjectName("rangeDate")
            sl.addWidget(val)
            setattr(self, attr, val)
        sl.addStretch(1)
        self.days_lab = QLabel("")
        self.days_lab.setObjectName("rangeDays")
        sl.addWidget(self.days_lab)
        lay.addWidget(bar)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.hint = QLabel("")
        self.hint.setObjectName("rangeHint")
        foot.addWidget(self.hint)
        foot.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("ghostBtn")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.close)
        self.apply_btn = QPushButton("应用")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.setCursor(Qt.PointingHandCursor)
        self.apply_btn.setFixedHeight(30)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.apply)
        foot.addWidget(cancel)
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)

        self.setFixedWidth(16 * 2 + CalendarMonth.CELL_W * 7 * 2 + 14 + 2)

    # ---- 状态
    def _visible_range(self) -> tuple[date | None, date | None]:
        if self.selecting and self.anchor is not None:
            h = self.hover or self.anchor
            return (self.anchor, h) if self.anchor <= h else (h, self.anchor)
        return self.start, self.end

    def _sync_all(self):
        self._sync_calendars()
        self._sync_summary()

    def _sync_calendars(self):
        s, e = self._visible_range()
        left = self.left_month
        right = add_months(left, 1)
        can_prev = left > month_first(self.min_date)
        can_next = left < self.max_left
        for cal, ym in ((self.left_cal, left), (self.right_cal, right)):
            cal.set_state(year=ym.year, month=ym.month, start=s, end=e,
                          hover=self.hover, anchor=self.anchor, selecting=self.selecting,
                          today=self.today, min_date=self.min_date,
                          can_prev=can_prev, can_next=can_next)

    def _sync_summary(self):
        s, e = self._visible_range()
        self.start_lab.setText(s.isoformat() if s else "—")
        self.end_lab.setText(e.isoformat() if e else "—")
        days_text = ""
        if s and e:
            days_text = f"共 {(e - s).days + 1} 天"
            if s == e and not self.selecting:
                days_text += " · 按小时"
        self.days_lab.setText(days_text)
        if self.selecting:
            self.hint.setText("请选择结束日期（再次点击同一天即为单日）")
        else:
            self.hint.setText("点击日历选择起止日期 · 单日按小时展示 · Enter 应用 / Esc 取消")
        self.hint.setProperty("selecting", self.selecting)
        self.hint.style().unpolish(self.hint)
        self.hint.style().polish(self.hint)

    def set_hover(self, d: date | None):
        if d == self.hover:
            return
        self.hover = d
        if self.selecting:
            self._sync_all()
        else:
            self._sync_calendars()

    # ---- 交互
    def pick_date(self, d: date):
        if d is None:
            return
        d = min(max(d, self.min_date), self.today)
        if self.selecting and self.anchor is not None:
            self.start, self.end = ((self.anchor, d) if self.anchor <= d else (d, self.anchor))
            self.anchor = None
            self.hover = None
            self.selecting = False
        else:
            self.anchor = d
            self.start = self.end = d
            self.selecting = True
        self._sync_all()

    def _shift(self, delta: int):
        lo, hi = month_first(self.min_date), self.max_left
        new_left = min(max(add_months(self.left_month, delta), lo), hi)
        if new_left != self.left_month:
            self.left_month = new_left
            self._sync_calendars()

    def _apply_preset(self, key: str):
        t = self.today
        if key == "14d":
            s, e = t - timedelta(days=13), t
        elif key == "month":
            s, e = t.replace(day=1), t
        elif key == "last_month":
            e = t.replace(day=1) - timedelta(days=1)
            s = e.replace(day=1)
        else:
            s, e = date(t.year, 1, 1), t
        if e < self.min_date:
            return
        self.start, self.end = max(s, self.min_date), e
        self.anchor = None
        self.hover = None
        self.selecting = False
        self.left_month = self._initial_month(self.start, self.end)
        self._sync_all()

    def apply(self):
        s, e = self._visible_range()
        if not (s and e):
            return
        self.applied.emit(s, e)
        self.close()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.closed.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.apply()
            return
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------- 图表
class TimeSeriesChart(QWidget):
    """时间序列图：柱状（bar）或面积（area），带悬停气泡。

    points: [{"label": 轴标签, "tip": 悬停标题, "value": 数值}]
    """

    def __init__(self, color: str = ORANGE, style: str = "bar", parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._style = style
        self._points: list[dict] = []
        self._tip_fmt = lambda v: f"{v:,.2f}"          # noqa: E731
        self._empty = "暂无数据"
        self._hover = -1
        self._left = 40.0
        self._slot = 10.0
        self.setMouseTracking(True)
        self.setMinimumHeight(80)

    def set_data(self, points, tip_fmt=None, empty: str = "暂无数据"):
        self._points = points or []
        if tip_fmt:
            self._tip_fmt = tip_fmt
        self._empty = empty
        self._hover = -1
        self.update()

    # ---- 交互
    def mouseMoveEvent(self, event):
        if not self._points:
            return
        x = event.position().x()
        idx = int((x - self._left) // max(1.0, self._slot))
        idx = max(0, min(len(self._points) - 1, idx))
        if x < self._left - self._slot * 0.5 or x > self.width() + 2:
            idx = -1
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, event):
        if self._hover != -1:
            self._hover = -1
            self.update()

    # ---- 绘制
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        # 全零也走空状态，避免画出一张只有坐标轴的空图
        if not self._points or all(float(pt["value"]) <= 0 for pt in self._points):
            p.setFont(font(FONT, 11))
            p.setPen(QColor(MUTED))
            p.drawText(self.rect().adjusted(24, 0, -24, 0),
                       int(Qt.AlignCenter | Qt.TextWordWrap), self._empty)
            p.end()
            return

        values = [float(pt["value"]) for pt in self._points]
        top, step = axis_scale(max(values))

        f_axis = font(NUM, 10)
        fm_axis = QFontMetrics(f_axis)
        ticks = [top, step, 0.0]
        fmt_axis = axis_fmt_for(top)
        gutter = max(fm_axis.horizontalAdvance(fmt_axis(t)) for t in ticks) + 14
        left = min(gutter, w * 0.28)
        plot = QRectF(left, 10, max(12.0, w - left - 4), max(12.0, h - 10 - 24))
        n = len(self._points)
        slot = plot.width() / n
        self._left, self._slot = left, slot

        # 网格 + Y 轴刻度
        p.setFont(f_axis)
        for i, val in enumerate(ticks):
            y = plot.top() + plot.height() * i / 2
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(left, y), QPointF(plot.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 8, left - 10, 16),
                       int(Qt.AlignRight | Qt.AlignVCenter), fmt_axis(val))

        # 数据
        if self._style == "area":
            self._paint_area(p, plot, slot, values, top)
        else:
            self._paint_bars(p, plot, slot, values, top)

        # X 轴标签
        f_x = font(NUM, 10)
        fm_x = QFontMetrics(f_x)
        p.setFont(f_x)
        p.setPen(QColor(MUTED))
        sample = max(fm_x.horizontalAdvance(pt["label"]) for pt in self._points)
        need = sample + 16
        step = max(1, int(math.ceil(need / max(1.0, slot))), int(math.ceil(n / 8)))
        shown = set(range(0, n, step))
        if n - 1 not in shown and (n - 1) % step > step / 2:
            shown.add(n - 1)
        for i in sorted(shown):
            cx = plot.left() + slot * (i + 0.5)
            text = self._points[i]["label"]
            tw = fm_x.horizontalAdvance(text)
            x = min(max(cx - tw / 2, 0), w - tw)
            p.drawText(QPointF(x, h - 6), text)

        # 悬停气泡
        if 0 <= self._hover < n:
            self._paint_tip(p, plot, slot, top)

        p.end()

    def _paint_bars(self, p, plot, slot, values, top):
        bw = min(26.0, max(2.0, slot * 0.62))
        for i, v in enumerate(values):
            if v <= 0:
                continue
            hgt = plot.height() * v / top
            cx = plot.left() + slot * (i + 0.5)
            rect = QRectF(cx - bw / 2, plot.bottom() - hgt, bw, hgt)
            base = (QColor(self._color).lighter(126) if i == self._hover
                    else QColor(self._color))
            grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
            grad.setColorAt(0.0, base.lighter(114))
            grad.setColorAt(1.0, base)
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            radius = min(3.0, bw / 2)
            if hgt > radius * 2:
                path = QPainterPath()
                path.addRoundedRect(rect, radius, radius)
                p.fillPath(path, grad)
                p.fillRect(QRectF(rect.left(), rect.top() + radius,
                                  rect.width(), max(0.0, rect.height() - radius)), grad)
            else:
                p.drawRect(rect)

    def _paint_area(self, p, plot, slot, values, top):
        pts = [QPointF(plot.left() + slot * (i + 0.5),
                       plot.bottom() - plot.height() * v / top)
               for i, v in enumerate(values)]
        if len(pts) < 2:
            return
        line = QPainterPath(pts[0])
        for a, b in zip(pts, pts[1:]):
            cx = (a.x() + b.x()) / 2
            line.cubicTo(QPointF(cx, a.y()), QPointF(cx, b.y()), b)
        fill = QPainterPath(line)
        fill.lineTo(QPointF(pts[-1].x(), plot.bottom()))
        fill.lineTo(QPointF(pts[0].x(), plot.bottom()))
        fill.closeSubpath()
        grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
        c1 = QColor(self._color)
        c1.setAlpha(150)
        c2 = QColor(self._color)
        c2.setAlpha(6)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawPath(fill)
        pen = QPen(QColor(self._color).lighter(112), 1.6)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)
        if 0 <= self._hover < len(pts):
            hp = pts[self._hover]
            p.setBrush(QColor(self._color).lighter(130))
            p.setPen(QPen(QColor(SURFACE), 2))
            p.drawEllipse(hp, 3.4, 3.4)

    def _paint_tip(self, p, plot, slot, top):
        pt = self._points[self._hover]
        f1, f2 = font(FONT, 10), font(NUM, 11, QFont.DemiBold)
        fm1, fm2 = QFontMetrics(f1), QFontMetrics(f2)
        t1, t2 = str(pt["tip"]), self._tip_fmt(pt["value"])
        w1, w2 = fm1.horizontalAdvance(t1), fm2.horizontalAdvance(t2)
        pad = 13
        tw = pad * 2 + w1 + 12 + w2
        th = 29.0
        cx = plot.left() + slot * (self._hover + 0.5)
        x = min(max(cx - tw / 2, 2.0), self.width() - tw - 2)
        v = float(pt["value"])
        bar_h = plot.height() * v / (top or 1.0)
        y = plot.bottom() - bar_h - th - 9
        y = max(2.0, y)
        rect = QRectF(x, y, tw, th)
        p.setPen(QPen(QColor(BORDER_2), 1))
        p.setBrush(QColor(SURFACE_3))
        p.drawRoundedRect(rect, th / 2, th / 2)
        p.setFont(f1)
        p.setPen(QColor(TEXT_2))
        p.drawText(QRectF(x + pad, y, w1 + 2, th), int(Qt.AlignLeft | Qt.AlignVCenter), t1)
        p.setFont(f2)
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(x + pad + w1 + 12, y, w2, th),
                   int(Qt.AlignLeft | Qt.AlignVCenter), t2)


def compute_trend(values, span_frac: float = 0.28, min_points: int = 4) -> list[float | None]:
    """LOWESS 风格局部加权线性回归趋势（滑窗 + 锚点抽样，长区间也保持毫秒级）。

    - 只用有效点，窗口取最近 k=max(5, ceil(有效点数 * span_frac)) 个有效点、tricube 权重；
    - 仅在首个到最后一个有效点之间取值，两端不外推；中间无数据日由相邻锚点线性插值给出趋势值；
    - 有效点不足 min_points 返回全 None；常数序列返回常数；非负输入的结果截断为非负；
    - 最近 k 点用随日期单调右移的滑窗选取（避免逐日排序），跨度超过 240 天时等距抽 240 个锚点拟合后
      逐日线性插值，最坏复杂度约 O(240 * m)，2000→今的十年区间也可即时返回。
    """
    seq = list(values or [])
    n = len(seq)
    out: list[float | None] = [None] * n
    pts: list[tuple[int, float]] = []
    for i, v in enumerate(seq):
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(fv):
            pts.append((i, fv))
    if n == 0 or len(pts) < min_points:
        return out
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    m = len(pts)
    if max(ys) - min(ys) <= 1e-12:
        for day in range(xs[0], xs[-1] + 1):
            out[day] = ys[0]
        return out
    nonneg = min(ys) >= 0.0
    k = min(m, max(5, int(math.ceil(m * span_frac))))
    span = xs[-1] - xs[0] + 1
    max_anchors = 240
    if span <= max_anchors:
        anchors = list(range(xs[0], xs[-1] + 1))
    else:
        step = (span - 1) / (max_anchors - 1)
        anchors = sorted({xs[0] + int(round(i * step)) for i in range(max_anchors)})
        anchors[-1] = xs[-1]
    avals: list[float] = []
    start = 0
    for day in anchors:
        # xs 有序：最近 k 个有效点必为连续窗口，且随 day 单调右移
        while start + k < m and abs(xs[start + k] - day) < abs(xs[start] - day):
            start += 1
        win = range(start, start + k)
        far = max(abs(xs[j] - day) for j in win) or 1.0
        sw = swx = swxx = swy = swxy = 0.0
        for j in win:
            u = abs(xs[j] - day) / far
            if u >= 1.0:
                continue
            t = 1.0 - u * u * u
            w = t * t * t
            dx = xs[j] - day
            sw += w
            swx += w * dx
            swxx += w * dx * dx
            swy += w * ys[j]
            swxy += w * dx * ys[j]
        if sw <= 0:
            avals.append(avals[-1] if avals else ys[0])
            continue
        denom = sw * swxx - swx * swx
        if abs(denom) < 1e-12:
            val = swy / sw
        else:
            val = (swxx * swy - swx * swxy) / denom
        if not math.isfinite(val):
            val = ys[0]
        if nonneg and val < 0.0:
            val = 0.0
        avals.append(val)
    if len(anchors) == span:
        for day, val in zip(anchors, avals):
            out[day] = val
    else:
        for a in range(len(anchors) - 1):
            d0, d1 = anchors[a], anchors[a + 1]
            v0, v1 = avals[a], avals[a + 1]
            if d1 <= d0:
                out[d0] = v0
                continue
            for day in range(d0, min(d1, xs[-1]) + 1):
                out[day] = v0 + (v1 - v0) * (day - d0) / (d1 - d0)
        out[xs[-1]] = avals[-1]
    return out


class MultiLineChart(QWidget):
    """多序列按日折线图（价格变化窗口主图）。

    series: [{"name", "color", "values": [float | None, ...]}]；None 为断点；
    trend: 同结构虚线拟合趋势，与数据共用缩放窗口。
    交互：在图上点一下激活 → 滚轮缩放横轴（以光标位置为锚点）、按住拖动平移、双击复位；
    缩放窗口按日期保存，快照刷新（日期序列未变）时保持，不跳回全量。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._labels: list[str] = []
        self._tips: list[str] = []
        self._series: list[dict] = []
        self._trend: list[dict] = []
        self._empty = "暂无数据"
        self._unit = "¥"
        self._hover = -1
        self._plot = QRectF()
        self._slot = 1.0
        self._armed = False
        self._zoom_dates: tuple[str, str] | None = None
        self._press_pos: QPointF | None = None
        self._drag_lo = 0
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(160)

    # ---- 数据与坐标
    def set_data(self, labels, tips, series, empty: str = "暂无数据",
                 unit: str = "¥", trend=None):
        self._labels = [str(x) for x in (labels or [])]
        self._tips = [str(x) for x in (tips or self._labels)]
        self._series = [dict(s) for s in (series or [])]
        self._trend = [dict(s) for s in (trend or [])]
        self._empty = empty
        self._unit = unit
        self._hover = -1
        if self._zoom_dates:
            dates = self._date_list()
            lo = self._index_of(dates, self._zoom_dates[0])
            hi = self._index_of(dates, self._zoom_dates[1])
            if lo is None or hi is None or hi <= lo or (lo == 0 and hi == len(dates) - 1):
                self._zoom_dates = None
        self.update()

    def _values(self) -> list[float]:
        out: list[float] = []
        for s in self._series:
            for v in s.get("values") or []:
                if v is not None:
                    out.append(float(v))
        return out

    def _date_list(self) -> list[str]:
        out = []
        for i, tip in enumerate(self._tips or self._labels):
            if len(tip) >= 10 and tip[4] == "-" and tip[7] == "-":
                out.append(tip[:10])
            else:
                out.append(f"#{i}")
        return out

    @staticmethod
    def _index_of(dates: list[str], date_str: str) -> int | None:
        try:
            return dates.index(date_str)
        except ValueError:
            return None

    def visible_range(self) -> tuple[int, int]:
        """当前可见的全局索引闭区间（未缩放为 0..n-1）。"""
        n = len(self._labels)
        if n <= 0:
            return 0, -1
        if not self._zoom_dates:
            return 0, n - 1
        dates = self._date_list()
        lo = self._index_of(dates, self._zoom_dates[0])
        hi = self._index_of(dates, self._zoom_dates[1])
        if lo is None or hi is None or hi <= lo:
            return 0, n - 1
        return lo, hi

    def zoom_state(self) -> tuple[str, str] | None:
        return self._zoom_dates

    def _set_zoom(self, lo: int, hi: int):
        n = len(self._labels)
        if n <= 0:
            return
        lo = max(0, min(n - 1, lo))
        hi = max(lo, min(n - 1, hi))
        if lo <= 0 and hi >= n - 1:
            self._zoom_dates = None
        else:
            dates = self._date_list()
            self._zoom_dates = (dates[lo], dates[hi])
        self._hover = -1
        self.update()

    def reset_zoom(self):
        if self._zoom_dates:
            self._zoom_dates = None
            self._hover = -1
            self.update()

    def zoom_at(self, x: float, steps: float):
        """以横坐标 x 处的日期为锚点缩放 steps 档（正数放大，负数缩小）；已到边界自动复位。"""
        n = len(self._labels)
        if n < 3 or not steps:
            return
        lo, hi = self.visible_range()
        count = hi - lo + 1
        min_count = min(n, 6)
        new_count = int(round(count * (0.8 ** steps)))
        if new_count == count:
            new_count = count - 1 if steps > 0 else count + 1
        new_count = max(min_count, min(n, new_count))
        if new_count == count:
            return
        width = self._plot.width() or max(1.0, self.width() - 48.0)
        frac = (x - self._plot.left()) / width if self._plot.width() else 0.5
        frac = min(1.0, max(0.0, frac))
        anchor = lo + frac * (count - 1)
        new_lo = int(round(anchor - frac * (new_count - 1)))
        new_lo = max(0, min(n - new_count, new_lo))
        self._set_zoom(new_lo, new_lo + new_count - 1)

    # ---- 鼠标交互
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._armed = True
            self.setFocus(Qt.MouseFocusReason)
            self._press_pos = event.position()
            self._drag_lo = self.visible_range()[0]
            self.setCursor(Qt.OpenHandCursor if self._zoom_dates else Qt.CrossCursor)
            self.update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._press_pos is not None and (event.buttons() & Qt.LeftButton) and self._zoom_dates:
            lo, hi = self.visible_range()
            count = hi - lo + 1
            slot = self._plot.width() / max(1, count)
            dx = event.position().x() - self._press_pos.x()
            shift = int(round(-dx / max(1e-6, slot)))
            if shift:
                n = len(self._labels)
                new_lo = max(0, min(n - count, self._drag_lo + shift))
                if new_lo != lo:
                    self._set_zoom(new_lo, new_lo + count - 1)
            return
        if (not self._values() and not self._trend) or not self._plot.width():
            return
        lo, hi = self.visible_range()
        n_vis = hi - lo + 1
        if n_vis <= 0:
            return
        x = event.position().x()
        if x < self._plot.left() - 8 or x > self._plot.right() + 8:
            if self._hover != -1:
                self._hover = -1
                self.update()
            return
        local = int((x - self._plot.left()) / max(1e-6, self._slot))
        local = max(0, min(n_vis - 1, local))
        idx = lo + local
        if idx != self._hover:
            self._hover = idx
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._press_pos is not None:
            self._press_pos = None
            self.setCursor(Qt.OpenHandCursor if self._zoom_dates else Qt.CrossCursor)
            self.update()
        else:
            super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press_pos = None
            self.reset_zoom()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event):
        if not self._armed or len(self._labels) < 3:
            event.ignore()
            return
        dy = event.angleDelta().y()
        if not dy:
            event.ignore()
            return
        self.zoom_at(event.position().x(), dy / 120.0)
        event.accept()

    def leaveEvent(self, event):
        if self._hover != -1:
            self._hover = -1
            self.update()

    # ---- 绘制
    def _axis_fmt(self, top: float):
        if top >= 100:
            return lambda v: "0" if v <= 0 else f"{self._unit}{v:,.0f}"
        if top >= 10:
            return lambda v: "0" if v <= 0 else f"{self._unit}{v:.1f}"
        if top >= 1:
            return lambda v: "0" if v <= 0 else f"{self._unit}{v:.2f}"
        return lambda v: "0" if v <= 0 else f"{self._unit}{v:.3f}"

    def _paint_empty(self, p):
        p.setFont(font(FONT, 12))
        p.setPen(QColor(MUTED))
        p.drawText(self.rect().adjusted(24, 0, -24, 0),
                   int(Qt.AlignCenter | Qt.TextWordWrap), self._empty)

    def _paint_status(self, p, w: float):
        if not (self._armed or self._zoom_dates):
            return
        n = len(self._labels)
        if n < 3 and not self._zoom_dates:
            return
        if self._zoom_dates and n:
            lo, hi = self.visible_range()
            dates = self._date_list()
            span = f"{dates[lo][5:]}–{dates[hi][5:]}" if lo < len(dates) and not dates[lo].startswith("#") \
                else f"#{lo}–#{hi}"
            text = f"已缩放 {span}（{hi - lo + 1}/{n} 天）· 拖动平移 · 双击复位"
            fg = ORANGE_2
        else:
            text = "滚轮缩放横轴 · 拖动平移 · 双击复位"
            fg = MUTED
        f = font(FONT, 10)
        fm = QFontMetrics(f)
        tw = fm.horizontalAdvance(text) + 18
        rect = QRectF(max(6.0, w - tw - 8), 1.0, tw, 19.0)
        p.setPen(QPen(QColor(BORDER_2), 1))
        p.setBrush(QColor(SURFACE_2))
        p.drawRoundedRect(rect, 9, 9)
        p.setFont(f)
        p.setPen(QColor(fg))
        p.drawText(rect, int(Qt.AlignCenter), text)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        n_all = len(self._labels)
        if n_all == 0:
            self._paint_empty(p)
            p.end()
            return
        lo, hi = self.visible_range()
        labels = self._labels[lo:hi + 1]
        tips = self._tips[lo:hi + 1]
        series = [{"name": s.get("name", ""), "color": s.get("color") or ORANGE,
                   "values": list(s.get("values") or [])[lo:hi + 1]} for s in self._series]
        trend = [{"name": t.get("name", ""), "color": t.get("color") or ORANGE,
                  "values": list(t.get("values") or [])[lo:hi + 1]} for t in self._trend]
        n = len(labels)
        vals = [float(v) for s in series for v in s["values"] if v is not None]
        has_data = bool(vals) and max(vals) > 0
        trend_vals = [float(v) for t in trend for v in t["values"]
                      if v is not None and math.isfinite(float(v))]
        # 无真实值但落在拟合区间内（纯缺口窗口）时仍绘制趋势，不能提前走空态
        if n <= 0 or (not has_data and not trend_vals):
            self._paint_empty(p)
            self._paint_status(p, w)
            p.end()
            return
        scale_max = max(([max(vals)] if has_data else [0.0]) + trend_vals)
        top, step = axis_scale(scale_max, 3)
        ticks = [top, step * 2, step, 0.0]
        fmt = self._axis_fmt(top)
        f_axis = font(NUM, 10)
        fm_axis = QFontMetrics(f_axis)
        gutter = max(fm_axis.horizontalAdvance(fmt(t)) for t in ticks) + 14
        left = min(max(gutter, 34.0), w * 0.22)
        plot = QRectF(left, 10.0, max(20.0, w - left - 14.0), max(30.0, h - 10.0 - 26.0))
        slot = plot.width() / n
        self._plot, self._slot = plot, slot

        p.setFont(f_axis)
        for i, val in enumerate(ticks):
            y = plot.top() + plot.height() * i / (len(ticks) - 1)
            p.setPen(QPen(QColor(GRID), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 8, left - 10, 16),
                       int(Qt.AlignRight | Qt.AlignVCenter), fmt(val))

        f_x = font(NUM, 10)
        fm_x = QFontMetrics(f_x)
        p.setFont(f_x)
        p.setPen(QColor(MUTED))
        sample = max(fm_x.horizontalAdvance(lbl) for lbl in labels)
        step_x = max(1, int(math.ceil((sample + 16) / max(1.0, slot))),
                     int(math.ceil(n / 9)))
        shown = set(range(0, n, step_x))
        if n - 1 not in shown and (n - 1) % step_x > step_x / 2:
            shown.add(n - 1)
        for i in sorted(shown):
            cx = plot.left() + slot * (i + 0.5)
            text = labels[i]
            tw = fm_x.horizontalAdvance(text)
            x = min(max(cx - tw / 2, 0.0), w - tw)
            p.drawText(QPointF(x, h - 6), text)

        multi = len(series) > 1
        hover_local = self._hover - lo if lo <= self._hover <= hi else -1
        for si, s in enumerate(series):
            color = QColor(s.get("color") or ORANGE)
            values = list(s.get("values") or [])
            pts: list[QPointF | None] = []
            for i in range(n):
                v = values[i] if i < len(values) else None
                pts.append(None if v is None else QPointF(
                    plot.left() + slot * (i + 0.5),
                    plot.bottom() - plot.height() * float(v) / top))
            runs: list[list[QPointF]] = []
            cur: list[QPointF] = []
            for pt in pts:
                if pt is None:
                    if cur:
                        runs.append(cur)
                        cur = []
                else:
                    cur.append(pt)
            if cur:
                runs.append(cur)
            for run in runs:
                line = QPainterPath(run[0])
                for a, b in zip(run, run[1:]):
                    cx = (a.x() + b.x()) / 2
                    line.cubicTo(QPointF(cx, a.y()), QPointF(cx, b.y()), b)
                if not multi and len(run) >= 2:
                    fill = QPainterPath(line)
                    fill.lineTo(QPointF(run[-1].x(), plot.bottom()))
                    fill.lineTo(QPointF(run[0].x(), plot.bottom()))
                    fill.closeSubpath()
                    grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
                    c1 = QColor(color)
                    c1.setAlpha(96)
                    c2 = QColor(color)
                    c2.setAlpha(5)
                    grad.setColorAt(0.0, c1)
                    grad.setColorAt(1.0, c2)
                    p.setPen(Qt.NoPen)
                    p.setBrush(grad)
                    p.drawPath(fill)
                p.setPen(QPen(color, 1.9 if multi else 2.3, Qt.SolidLine,
                              Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                if len(run) >= 2:
                    p.drawPath(line)
                else:
                    # 孤立有效日（前后均为断点）：无论点数多少都画成圆点，不能因不连线而消失
                    p.setPen(Qt.NoPen)
                    p.setBrush(color)
                    p.drawEllipse(run[0], 4.2, 4.2)
            if n <= 48 or hover_local >= 0:
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                for pt in pts:
                    if pt is not None:
                        r = 5.0 if n == 1 else 2.6
                        p.drawEllipse(pt, r, r)
            if n == 1 and runs:
                label = f"{self._unit}{float(values[0]):,.2f}"
                f_v = font(NUM, 11, QFont.DemiBold)
                fm_v = QFontMetrics(f_v)
                p.setFont(f_v)
                p.setPen(QColor(s.get("color") or TEXT))
                if multi:
                    # 多序列单日：同一日期所有序列重合，统一在绘图区左上角错行标注
                    p.drawText(QRectF(plot.left() + 6, plot.top() + 2 + si * 15, 240, 15),
                               int(Qt.AlignLeft | Qt.AlignVCenter),
                               f"{s.get('name', '')}  {label}")
                else:
                    pt = runs[0][0]
                    tw = fm_v.horizontalAdvance(label)
                    p.drawText(QRectF(pt.x() - tw / 2 - 4, pt.y() - 26, tw + 8, 16),
                               int(Qt.AlignCenter), label)

        # 拟合趋势曲线：同色虚线、无面积、不参与数据点标记；裁剪在绘图区内避免越界
        if trend:
            p.save()
            p.setClipRect(plot.adjusted(-1.0, -1.0, 1.0, 1.0))
        for t in trend:
            color = QColor(t.get("color") or ORANGE)
            color.setAlpha(215)
            tvals = list(t.get("values") or [])
            tpts: list[QPointF | None] = []
            for i in range(n):
                v = tvals[i] if i < len(tvals) else None
                tpts.append(None if v is None else QPointF(
                    plot.left() + slot * (i + 0.5),
                    plot.bottom() - plot.height() * float(v) / top))
            trun: list[QPointF] = []
            truns: list[list[QPointF]] = []
            for pt in tpts:
                if pt is None:
                    if trun:
                        truns.append(trun)
                        trun = []
                else:
                    trun.append(pt)
            if trun:
                truns.append(trun)
            pen = QPen(color, 1.7 if multi else 2.0, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin)
            for run in truns:
                if len(run) >= 2:
                    line = QPainterPath(run[0])
                    for a, b in zip(run, run[1:]):
                        cx = (a.x() + b.x()) / 2
                        line.cubicTo(QPointF(cx, a.y()), QPointF(cx, b.y()), b)
                    p.setPen(pen)
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(line)
                else:
                    p.setPen(Qt.NoPen)
                    p.setBrush(color)
                    p.drawEllipse(run[0], 3.0, 3.0)
        if trend:
            p.restore()

        if 0 <= hover_local < n:
            self._paint_hover(p, plot, slot, n, series, trend, tips, labels, hover_local)
        self._paint_status(p, w)
        p.end()

    def _paint_hover(self, p, plot, slot, n, series, trend, tips, labels, idx):
        x = plot.left() + slot * (idx + 0.5)
        p.setPen(QPen(QColor(BORDER_2), 1, Qt.DashLine))
        p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        rows = []
        for s in series:
            values = s.get("values") or []
            v = values[idx] if idx < len(values) else None
            rows.append((s.get("name") or "",
                         None if v is None else f"{self._unit}{float(v):,.2f}",
                         s.get("color") or TEXT_2))
        for t in trend:
            values = t.get("values") or []
            v = values[idx] if idx < len(values) else None
            if v is not None:
                rows.append((f"趋势 {t.get('name', '')}",
                             f"≈ {self._unit}{float(v):,.2f}",
                             t.get("color") or TEXT_2))
        f_t = font(FONT, 11)
        f_n = font(FONT, 11)
        f_v = font(NUM, 11, QFont.DemiBold)
        fm_t, fm_n, fm_v = QFontMetrics(f_t), QFontMetrics(f_n), QFontMetrics(f_v)
        title = tips[idx] if idx < len(tips) else labels[idx]
        pad, row_h = 11, 18
        name_w = max(fm_n.horizontalAdvance(nm) for nm, _, _ in rows) + 14
        val_w = max(fm_v.horizontalAdvance(val or "—") for _, val, _ in rows)
        tw = max(fm_t.horizontalAdvance(title), name_w + val_w + 6) + pad * 2
        th = 12 + 16 + len(rows) * row_h + 8
        bx = x + 14 if x + 14 + tw <= self.width() - 4 else max(4.0, x - 14 - tw)
        by = plot.top() + 6
        p.setPen(QPen(QColor(BORDER_2), 1))
        p.setBrush(QColor("#0F141C"))
        p.drawRoundedRect(QRectF(bx, by, tw, th), 9, 9)
        p.setFont(f_t)
        p.setPen(QColor(TEXT_2))
        p.drawText(QRectF(bx + pad, by + 8, tw - pad * 2, 16),
                   int(Qt.AlignLeft | Qt.AlignVCenter), title)
        for i, (nm, val, color) in enumerate(rows):
            y = by + 28 + i * row_h
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(bx + pad + 3, y + row_h / 2), 3.2, 3.2)
            p.setFont(f_n)
            p.setPen(QColor(TEXT_2))
            p.drawText(QRectF(bx + pad + 12, y, name_w, row_h),
                       int(Qt.AlignLeft | Qt.AlignVCenter), nm)
            p.setFont(f_v)
            p.setPen(QColor(TEXT if val is not None else MUTED))
            p.drawText(QRectF(bx + pad + 12 + name_w, y, tw - pad * 2 - 12 - name_w, row_h),
                       int(Qt.AlignRight | Qt.AlignVCenter), val if val is not None else "—")


class RankBars(QWidget):
    """横向排名条：模型名 | 条形 | 数值；用于价格变化窗口的模型区间对比。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._empty = "暂无数据"
        self.setMinimumHeight(110)

    def set_rows(self, rows, empty: str = "暂无数据"):
        self._rows = list(rows or [])
        self._empty = empty
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        if not self._rows:
            p.setFont(font(FONT, 11))
            p.setPen(QColor(MUTED))
            p.drawText(self.rect().adjusted(12, 0, -12, 0),
                       int(Qt.AlignCenter | Qt.TextWordWrap), self._empty)
            p.end()
            return
        row_h, top_pad = 26.0, 4.0
        max_rows = max(1, int((h - top_pad - 14) // row_h))
        rows = self._rows[:max_rows]
        max_v = max(float(r.get("value") or 0) for r in self._rows) or 1.0
        name_w = min(max(78.0, w * 0.30), 128.0)
        val_w = 76.0
        bar_x = 6 + name_w + 6
        bar_w = max(16.0, w - bar_x - val_w - 4)
        for i, r in enumerate(rows):
            y = top_pad + i * row_h
            selected = bool(r.get("selected"))
            color = QColor(r.get("color") or MUTED)
            cy = y + row_h / 2
            f_name = font(FONT, 11, QFont.DemiBold if selected else QFont.Normal)
            fm = QFontMetrics(f_name)
            p.setFont(f_name)
            p.setPen(QColor(TEXT if selected else TEXT_2))
            name = fm.elidedText(str(r.get("name") or ""), Qt.ElideRight, int(name_w))
            p.drawText(QRectF(6, y, name_w, row_h),
                       int(Qt.AlignLeft | Qt.AlignVCenter), name)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(SURFACE_2))
            p.drawRoundedRect(QRectF(bar_x, cy - 5.5, bar_w, 11), 5.5, 5.5)
            v = float(r.get("value") or 0)
            if v > 0:
                bw = max(3.0, bar_w * v / max_v)
                c = QColor(color)
                c.setAlpha(235 if selected else 130)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(bar_x, cy - 5.5, min(bw, bar_w), 11), 5.5, 5.5)
            p.setFont(font(NUM, 11, QFont.DemiBold if selected else QFont.Normal))
            p.setPen(QColor(TEXT if selected else TEXT_2))
            p.drawText(QRectF(bar_x + bar_w + 4, y, val_w - 4, row_h),
                       int(Qt.AlignRight | Qt.AlignVCenter), str(r.get("text") or ""))
        if len(self._rows) > max_rows:
            p.setFont(font(FONT, 10))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(6, top_pad + max_rows * row_h, w - 12, 14),
                       int(Qt.AlignLeft | Qt.AlignVCenter),
                       f"… 另有 {len(self._rows) - max_rows} 个模型")
        p.end()


class SparkDelegate(QStyledItemDelegate):
    """表格里的"近 7 日"迷你柱状图。"""

    def __init__(self, color: str = ORANGE, days: int = 7, parent=None):
        super().__init__(parent)
        self._color = QColor(color)
        self._days = days

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        r = option.rect
        if option.state & QStyle.State_Selected:
            bg = QColor("#26313F")
        elif index.row() % 2:
            bg = QColor("#12171E")
        else:
            bg = QColor(SURFACE)
        painter.fillRect(r, bg)

        vals = index.data(Qt.UserRole) or []
        vals = [float(v) for v in vals][-self._days:]
        vals = [0.0] * (self._days - len(vals)) + vals
        mx = max(vals) if vals and max(vals) > 0 else 1.0
        bar_w, gap = 5.0, 3.0
        total_w = self._days * bar_w + (self._days - 1) * gap
        x0 = r.left() + (r.width() - total_w) / 2
        base_y = r.top() + r.height() / 2 + 9
        for i, v in enumerate(vals):
            hgt = 0 if v <= 0 else max(2.0, 18.0 * v / mx)
            c = QColor(self._color)
            c.setAlpha(70 + int(160 * (v / mx)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(c)
            x = x0 + i * (bar_w + gap)
            if hgt > 0:
                painter.drawRoundedRect(QRectF(x, base_y - hgt, bar_w, hgt), 1.5, 1.5)
            else:
                painter.setBrush(QColor(BORDER_2))
                painter.drawEllipse(QPointF(x + bar_w / 2, base_y - 1.0), 1.0, 1.0)
        painter.restore()


class SessionTable(QTableWidget):
    """带空状态文案的表格。"""

    def __init__(self, rows: int, cols: int, parent=None):
        super().__init__(rows, cols, parent)
        self.empty_text = "暂无数据"
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.NoFocus)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(36)
        self.horizontalHeader().setFixedHeight(32)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setFrameShape(QFrame.NoFrame)
        self.setAlternatingRowColors(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.rowCount() == 0:
            p = QPainter(self.viewport())
            p.setRenderHint(QPainter.TextAntialiasing)
            p.setFont(font(FONT, 11))
            p.setPen(QColor(MUTED))
            p.drawText(self.viewport().rect(), Qt.AlignCenter, self.empty_text)
            p.end()


# ---------------------------------------------------------------- 后台扫描
class Scanner(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, ctx, interval: float):
        super().__init__()
        self.ctx = ctx
        self.interval = interval
        self.wake = threading.Event()
        self.stop_flag = False
        self.paused = False
        self.round_no = 0

    def nudge(self):
        self.wake.set()

    def stop(self):
        self.stop_flag = True
        self.wake.set()

    def run(self):
        while not self.stop_flag:
            if not self.paused:
                try:
                    snap = core.collect(replace(self.ctx, args=copy.copy(self.ctx.args)))
                    self.round_no += 1
                    self.ready.emit((snap, self.round_no))
                except Exception as exc:
                    self.failed.emit(f"{type(exc).__name__}: {exc}")
            self.wake.wait(self.interval)
            self.wake.clear()


class PriceUpdater(QThread):
    """手动“更新定价”的后台线程：只在用户点击时联网，失败不抛到主线程。"""

    done = Signal(object)

    def __init__(self, book: dict, timeout: float = 10.0, parent=None):
        super().__init__(parent)
        self.book = book
        self.timeout = timeout

    def run(self):
        try:
            res = core.refresh_price_book(self.book, timeout=self.timeout)
        except Exception as exc:
            res = {"ok": 0, "failed": 0, "models": 0, "vendors": [], "book": None,
                   "error": f"{type(exc).__name__}: {exc}"}
        self.done.emit(res)


# ---------------------------------------------------------------- 主窗口
METRICS = [("cost", "消费"), ("requests", "请求"), ("tokens", "Tokens"),
           ("credits", "积分")]
# 指标 -> (颜色, 图表样式)；主图与详情窗口共用，避免两处映射漂移
METRIC_STYLE = {"cost": (ORANGE, "bar"), "requests": (BLUE, "area"),
                "tokens": (SKY, "bar"), "credits": (VIOLET, "bar")}


class MainWindow(QWidget):
    HEADS = ["#", "任务", "模型", "子 agent", "近 7 日", "请求", "输入", "命中率",
             "输出", "总 Token", "积分", "费用 (CNY)"]
    WIDTHS = [36, 0, 100, 84, 76, 60, 72, 62, 68, 82, 78, 88]
    SORTS = [None, "title", "model", "subagents", None, "requests", "prompt",
             "hit", "output", "total", "credit", "cost"]

    def __init__(self, opts):
        super().__init__()
        self.opts = opts
        self.setObjectName("root")
        self.setWindowTitle(f"WorkBuddy Token 费用看板  v{VERSION}")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowSystemMenuHint)
        self.setMinimumSize(1120, 740)
        self.resize(1280, 900)

        self.last_snap = None
        self.prev_snap = None
        self.range_key = getattr(opts, "range", "today") or "today"
        self.custom_start: date | None = None
        self.custom_end: date | None = None
        self._range_popup = None
        self._price_updater = None
        since_opt = getattr(opts, "since", "") or ""
        until_opt = getattr(opts, "until", "") or ""
        if since_opt and until_opt:
            try:
                s = date.fromisoformat(since_opt)
                e = date.fromisoformat(until_opt)
                today = datetime.now(core.CN_TZ).date()
                self.custom_start, self.custom_end = clamp_range(s, e, today)
                self.range_key = "custom"
            except ValueError:
                pass
        if self.range_key != "custom" and self.range_key not in {k for k, _ in RANGES}:
            self.range_key = "today"
        if self.range_key == "custom" and not (self.custom_start and self.custom_end):
            self.range_key = "today"
        self.metric_key = "cost"
        self.sort_key = "cost"
        self.sort_rev = True
        self.cost_scope = "all"   # all=平台+自付 API, wb=仅平台, api=仅自付 API
        self.model_filter = ""    # ""=全部模型汇总；否则为单个规范模型名
        self._price_window = None
        self.rows: list[dict] = []
        self.view_rows: list[dict] = []
        self.details: dict = {}
        self._base_status = "正在扫描…"
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._restore_status)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.titlebar = self._build_titlebar()
        outer.addWidget(self.titlebar)

        content = QWidget()
        content.setObjectName("root")
        lay = QVBoxLayout(content)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(12)
        lay.addWidget(self._build_toolbar())
        lay.addLayout(self._build_kpi())
        lay.addWidget(self._build_chart_card(), 4)
        lay.addWidget(self._build_table_card(), 5)
        lay.addLayout(self._build_status())
        outer.addWidget(content, 1)

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(16, 16)
        self._grip.setStyleSheet("background: transparent;")

        self.ctx = self._make_ctx()
        self._sync_price_label()
        self.scanner = Scanner(self.ctx, opts.interval)
        self.scanner.ready.connect(self.on_snapshot)
        self.scanner.failed.connect(lambda m: self.status.setText("扫描异常：" + m))
        self.scanner.start()
        self._restore_status()

    # ---------- 标题栏
    def _build_titlebar(self):
        bar = QFrame()
        bar.setObjectName("titlebar")
        bar.setFixedHeight(56)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(10)

        icon = QLabel()
        pm = QPixmap(str(resource("assets/app_icon.ico")))
        if not pm.isNull():
            icon.setPixmap(pm.scaled(22, 22, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        icon.setFixedSize(24, 24)
        lay.addWidget(icon)

        name = QLabel("WorkBuddy Token 费用看板")
        name.setObjectName("appname")
        lay.addWidget(name)
        ver = QLabel(f"v{VERSION}")
        ver.setObjectName("version")
        ver.setFixedHeight(20)
        ver.setAlignment(Qt.AlignCenter)
        lay.addWidget(ver, 0, Qt.AlignVCenter)
        lay.addStretch(1)

        self.live_pill = QFrame()
        self.live_pill.setObjectName("livePill")
        pl = QHBoxLayout(self.live_pill)
        pl.setContentsMargins(9, 3, 11, 3)
        pl.setSpacing(4)
        self.dot = PulseDot(GREEN)
        pl.addWidget(self.dot)
        self.live_text = QLabel("实时刷新 · 3s")
        self.live_text.setObjectName("liveText")
        pl.addWidget(self.live_text)
        lay.addWidget(self.live_pill)
        lay.addSpacing(6)

        self.pin_btn = QPushButton("置顶")
        self.pin_btn.setObjectName("toggle")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setCursor(Qt.PointingHandCursor)
        self.pin_btn.setChecked(bool(getattr(self.opts, "topmost", False)))
        self.pin_btn.clicked.connect(lambda *_: self.toggle_topmost())
        lay.addWidget(self.pin_btn)

        for text, slot, name_ in (("—", self.showMinimized, "winbtn"),
                                  ("✕", self.close, "winclose")):
            b = QPushButton(text)
            b.setObjectName(name_)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda *_, s=slot: s())
            lay.addWidget(b)

        bar.mousePressEvent = self._bar_press
        bar.mouseMoveEvent = self._bar_move
        bar.mouseReleaseEvent = self._bar_release
        self._drag = None
        return bar

    def _bar_press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _bar_move(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def _bar_release(self, e):
        self._drag = None

    # ---------- 工具栏
    def _build_toolbar(self):
        card = QFrame()
        card.setObjectName("card")
        card.setFixedHeight(86)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(6)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(self._muted("时间维度"))
        self.range_seg = Segmented(RANGES, self.range_key)
        self.range_seg.changed.connect(self.on_range_changed)
        row1.addWidget(self.range_seg)
        self.range_btn = DateRangeButton()
        self.range_btn.clicked.connect(lambda *_: self.open_range_popup())
        row1.addWidget(self.range_btn)
        self.trend_btn = QPushButton("价格变化")
        self.trend_btn.setObjectName("entryBtn")
        self.trend_btn.setCursor(Qt.PointingHandCursor)
        self.trend_btn.setFixedHeight(30)
        self.trend_btn.setToolTip(
            "打开「价格变化」窗口：按日查看 100 积分折算金额（元/日 = 当日平台折算金额 ÷ 当日积分 × 100），"
            "支持自定义日期范围与多模型对比")
        self.trend_btn.clicked.connect(lambda *_: self.open_price_window())
        row1.addWidget(self.trend_btn)
        row1.addStretch(1)

        row1.addWidget(self._muted("模型视图"))
        self.model_box = ChevronCombo([MODEL_FILTER_ALL])
        self.model_box.setFixedWidth(170)
        self.model_box.setToolTip("查看全部模型汇总，或选择单个模型仅查看该模型的数据（KPI / 图表 / 任务表 / 详情 / 导出联动）")
        self.model_box.currentTextChanged.connect(self.on_model_changed)
        row1.addWidget(self.model_box)

        self.price_btn = QPushButton("更新定价")
        self.price_btn.setObjectName("toggle")
        self.price_btn.setCursor(Qt.PointingHandCursor)
        self.price_btn.setToolTip(
            "联网拉取各模型厂商官方定价（DeepSeek / 智谱 / Kimi / MiniMax / 腾讯混元），"
            "更新本地价表并重新计价")
        self.price_btn.clicked.connect(lambda *_: self.update_pricing())
        if getattr(self.opts, "offline", False):
            self.price_btn.setEnabled(False)
            self.price_btn.setToolTip("离线模式：不联网更新定价，使用内置价表")
        row1.addWidget(self.price_btn)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(lambda *_: self.scanner.nudge())
        row1.addWidget(self.refresh_btn)

        self.interval_box = ChevronCombo(["1s", "2s", "3s", "5s", "10s"])
        self.interval_box.setFixedWidth(66)
        self.interval_box.setToolTip("自动刷新间隔")
        cur = f"{int(self.opts.interval)}s" if float(self.opts.interval).is_integer() else "3s"
        self.interval_box.setCurrentText(cur if cur in ("1s", "2s", "3s", "5s", "10s") else "3s")
        self.interval_box.currentTextChanged.connect(lambda *_: self.interval_changed())
        row1.addWidget(self.interval_box)

        self.pause_btn = QPushButton("暂停")
        self.pause_btn.setObjectName("toggle")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setCursor(Qt.PointingHandCursor)
        self.pause_btn.clicked.connect(lambda *_: self.toggle_pause())
        row1.addWidget(self.pause_btn)

        self.export_btn = QPushButton("导出")
        self.export_btn.setObjectName("primary")
        self.export_btn.setCursor(Qt.PointingHandCursor)
        menu = QMenu(self.export_btn)
        menu.addAction("导出当前范围 CSV（逐会话）", lambda: self.export("csv"))
        menu.addAction("导出当前范围 JSON（含每日/分时）", lambda: self.export("json"))
        self.export_btn.setMenu(menu)
        row1.addWidget(self.export_btn)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(self._muted("计价范围"))
        self.scope = ChevronCombo(["按模型动态计价", "未定价模型按 Flash 估算"])
        self.scope.setFixedWidth(190)
        self.scope.currentTextChanged.connect(lambda _: self.filters_changed())
        row2.addWidget(self.scope)

        row2.addWidget(self._muted("峰谷计价"))
        self.peak = ChevronCombo(["按时间自动", "全部按高峰", "全部按闲时"])
        self.peak.setFixedWidth(118)
        self.peak.currentTextChanged.connect(lambda _: self.filters_changed())
        row2.addWidget(self.peak)
        row2.addWidget(self._sep())

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索任务标题")
        self.search.setFixedWidth(170)
        self.search.setMinimumHeight(30)
        pal = self.search.palette()
        pal.setColor(QPalette.PlaceholderText, QColor(MUTED))
        self.search.setPalette(pal)
        self.search.textChanged.connect(lambda *_: self.redraw_table())
        row2.addWidget(self.search)

        self.exclude = QPushButton("排除本窗口")
        self.exclude.setObjectName("toggle")
        self.exclude.setCheckable(True)
        self.exclude.setCursor(Qt.PointingHandCursor)
        self.exclude.clicked.connect(lambda *_: self.filters_changed())
        row2.addWidget(self.exclude)
        row2.addStretch(1)
        self.range_note = QLabel("")
        self.range_note.setObjectName("hint")
        row2.addWidget(self.range_note)
        outer.addLayout(row2)
        self._sync_range_controls()
        return card

    def _muted(self, text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("hint")
        return lab

    def _sep(self) -> QFrame:
        line = QFrame()
        line.setFixedSize(1, 18)
        line.setStyleSheet(f"background:{BORDER};")
        return line

    # ---------- KPI
    def _build_kpi(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        self.kpi_cost = KpiCard("消费金额", ORANGE)
        self.kpi_req = KpiCard("API 请求次数", BLUE)
        self.kpi_tokens = KpiCard("Tokens", SKY)
        self.kpi_hit = KpiCard("缓存命中率", GREEN)
        self.kpi_credit = KpiCard("积分", VIOLET)
        self.kpi_eff = EfficiencyCard()

        self.scope_btn = QPushButton(SCOPE_LABELS["all"])
        self.scope_btn.setObjectName("miniToggle")
        self.scope_btn.setFixedHeight(18)
        self.scope_btn.setCursor(Qt.PointingHandCursor)
        self.scope_btn.setToolTip(
            "切换金额口径：全部调用（平台 + 自付 API）/ 仅平台调用 / 仅自付 API；本地部署始终 ¥0")
        self.scope_btn.clicked.connect(self.toggle_cost_scope)
        self.kpi_cost.add_accessory(self.scope_btn)

        for c in (self.kpi_cost, self.kpi_req, self.kpi_tokens, self.kpi_hit,
                  self.kpi_credit, self.kpi_eff):
            row.addWidget(c, 1)
        return row

    def toggle_cost_scope(self):
        self.cost_scope = SCOPE_NEXT[self.cost_scope]
        self.scope_btn.setText(SCOPE_LABELS[self.cost_scope])
        if self.last_snap:
            self._refresh_all()
            self._refresh_details()

    def on_model_changed(self, text: str):
        """模型视图：全部模型汇总 / 单个模型；只切换读取的留档，不重扫日志。"""
        self.model_filter = "" if text == MODEL_FILTER_ALL else text
        if self.last_snap:
            self._refresh_all()
            self._refresh_details()

    def _sync_model_options(self, snap):
        """按快照动态刷新模型下拉项，保留当前选中；选中模型消失时回到全部模型。"""
        models = []
        for item in model_overview(snap):
            if item["all_requests"] > 0:
                models.append((item["model"], item["all_requests"], item["all_tokens"]))
        models.sort(key=lambda x: (-x[1], x[0]))
        labels = [MODEL_FILTER_ALL] + [m for m, _, _ in models]
        current = [self.model_box.itemText(i) for i in range(self.model_box.count())]
        self.model_box.blockSignals(True)
        if current != labels:
            self.model_box.clear()
            self.model_box.addItems(labels)
        for i, (m, req, tok) in enumerate(models, 1):
            self.model_box.setItemData(
                i, f"{m}\n累计 {req:,} 次请求 · {fmt_tokens(tok)} tokens（全部时间）",
                Qt.ToolTipRole)
        if self.model_filter and self.model_filter in labels:
            self.model_box.setCurrentText(self.model_filter)
        else:
            if self.model_filter:
                self.model_filter = ""
            self.model_box.setCurrentIndex(0)
        self.model_box.blockSignals(False)

    # ---------- 价格变化窗口
    def open_price_window(self):
        if not self.last_snap:
            self.toast("正在扫描本地会话，请稍后再打开价格变化")
            return
        win = self._price_window
        if win is None:
            win = PriceChangeWindow(self)
            win.closed.connect(lambda w=win: self._forget_price_window(w))
            self._price_window = win
            scr = QApplication.screenAt(self.frameGeometry().center()) \
                or QApplication.primaryScreen()
            avail = scr.availableGeometry()
            win.move(avail.left() + max(8, (avail.width() - win.width()) // 2),
                     avail.top() + max(8, (avail.height() - win.height()) // 2))
        win.set_snapshot(self.last_snap)
        win.show()
        win.raise_()
        win.activateWindow()

    def _forget_price_window(self, win):
        if self._price_window is win:
            self._price_window = None
        win.deleteLater()

    # ---------- 主图表
    def _build_chart_card(self):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(206)
        card.setMaximumHeight(340)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.chart_title = QLabel("消费金额（CNY）")
        self.chart_title.setObjectName("cardTitle")
        head.addWidget(self.chart_title)
        self.chart_total = QLabel("¥0.00")
        self.chart_total.setStyleSheet(
            f"color:{TEXT}; font-family:'{NUM}'; font-size:17px; font-weight:700;")
        head.addWidget(self.chart_total)
        self.chart_meta = QLabel("")
        self.chart_meta.setObjectName("cardMeta")
        head.addWidget(self.chart_meta)
        head.addStretch(1)
        self.metric_seg = Segmented(METRICS, self.metric_key)
        self.metric_seg.changed.connect(self.on_metric_changed)
        head.addWidget(self.metric_seg)
        lay.addLayout(head)

        self.chart = TimeSeriesChart(ORANGE, "bar")
        self.chart.setMinimumHeight(120)
        self.chart.set_data([], empty="正在扫描本地会话…")
        lay.addWidget(self.chart, 1)
        return card

    # ---------- 表格
    def _build_table_card(self):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(160)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 8, 0)
        head.setSpacing(8)
        self.table_title = QLabel("任务明细")
        self.table_title.setObjectName("sectionTitle")
        head.addWidget(self.table_title)
        self.table_hint = QLabel("")
        self.table_hint.setObjectName("hint")
        head.addWidget(self.table_hint)
        head.addStretch(1)
        tip = QLabel("点击任意任务 → 查看该任务的图表")
        tip.setObjectName("hint")
        head.addWidget(tip)
        lay.addLayout(head)

        self.table = SessionTable(0, len(self.HEADS))
        self.table.setHorizontalHeaderLabels(self.HEADS)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setSectionResizeMode(QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        for i, w in enumerate(self.WIDTHS):
            if w:
                self.table.setColumnWidth(i, w)
        hh.sectionClicked.connect(self.sort_by)
        self.table.cellClicked.connect(self._cell_clicked)
        self.table.setItemDelegateForColumn(4, SparkDelegate(ORANGE))
        self.table.empty_text = "正在扫描本地会话…"
        lay.addWidget(self.table, 1)
        return card

    # ---------- 状态栏
    def _build_status(self):
        row = QHBoxLayout()
        row.setSpacing(10)
        self.status = QLabel("正在扫描…")
        self.status.setObjectName("status")
        row.addWidget(self.status)
        row.addStretch(1)
        self.ver_label = QLabel("")
        self.ver_label.setObjectName("status")
        row.addWidget(self.ver_label)
        return row

    def _price_short(self) -> str:
        if self.ctx.price_time:
            stamp = datetime.fromtimestamp(self.ctx.price_time, core.CN_TZ).strftime("%m-%d %H:%M")
            return f"价表更新于 {stamp}（{len(self.ctx.price_book)} 个模型）"
        return self.ctx.price_source

    def _sync_price_label(self):
        self.ver_label.setText(
            f"v{VERSION}  ·  {self._price_short()}  ·  只读数据源")

    # ---------- 上下文
    def _make_ctx(self):
        args = argparse.Namespace(
            root=str(self.opts.root), title=self.opts.title,
            all_models=False, include_pro=False, exclude_current=False,
            peak="auto", since="", until="", holidays="", offline=self.opts.offline,
            top=0, csv="", json="", list=False, pause=False, no_pause=True,
            watch=0.0, once=True, count=0, price_refresh=600.0, model_filter="",
        )
        root = Path(self.opts.root).expanduser().resolve()
        price_book, source, price_time = core.load_price_book(
            use_cache=not self.opts.offline)
        meta, note = core.load_session_meta(root / "workbuddy.db")
        active = core.load_active_ids(root / "sessions")
        return core.Context(
            args=args, root=root, price_book=price_book, price_source=source,
            price_time=price_time, meta=meta, meta_note=note,
            active_ids=active, excluded_active=set(), since=None, until=None,
            holidays=set(), endpoints=core.load_model_endpoints(root),
        )

    # ---------- 更新定价（仅手动触发，离线模式禁用）
    def update_pricing(self):
        if getattr(self.opts, "offline", False) or self._price_updater is not None:
            return
        self.price_btn.setEnabled(False)
        self.price_btn.setText("更新中…")
        updater = PriceUpdater(self.ctx.price_book, timeout=10.0, parent=self)
        updater.done.connect(self._on_pricing_done)
        updater.finished.connect(updater.deleteLater)
        self._price_updater = updater
        updater.start()

    def _on_pricing_done(self, res: dict):
        self._price_updater = None
        offline = getattr(self.opts, "offline", False)
        self.price_btn.setEnabled(not offline)
        self.price_btn.setText("更新定价")
        if res.get("error"):
            self.toast(f"定价更新失败：{res['error']}", 8000)
            return
        per_vendor = "；".join(
            f"{v['name']} {'成功 ' + str(v['count']) + ' 个' if v['ok'] else '失败'}"
            for v in res.get("vendors", []))
        if res.get("ok"):
            self.ctx.price_book = res["book"]
            self.ctx.price_time = float(res.get("updated_at") or time.time())
            stamp = datetime.fromtimestamp(self.ctx.price_time, core.CN_TZ).strftime("%m-%d %H:%M")
            self.ctx.price_source = (
                f"本地价表（在线更新于 {stamp} · {res.get('models', 0)} 个模型）")
            self._sync_price_label()
            self.scanner.nudge()
            if self.scanner.paused and self.last_snap is not None:
                snap = core.collect(replace(self.ctx, args=copy.copy(self.ctx.args)))
                self.on_snapshot((snap, self.scanner.round_no), keep_prev=True)
        self.price_btn.setToolTip(per_vendor)
        self.toast(core.refresh_summary_text(res) + (" · 已重新计价" if res.get("ok") else ""),
                   8000)

    # ---------- 交互
    def on_range_changed(self, key: str):
        self.range_key = key
        self.range_seg.set_value(key)
        self._sync_range_controls()
        if self.last_snap:
            self.on_snapshot((self.last_snap, self.scanner.round_no), keep_prev=True)

    def _effective_range(self, snap) -> tuple[date, date]:
        """当前时间维度实际覆盖的起止日期（含端点），供范围按钮与导出使用。"""
        today = date.fromisoformat(snap.today)
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return self.custom_start, self.custom_end
        if self.range_key not in {k for k, _ in RANGES}:
            return today, today
        days = sorted(snap.daily_total)
        earliest = date.fromisoformat(days[0]) if days else None
        return preset_bounds(today, self.range_key, earliest)

    def _sync_range_controls(self):
        snap = self.last_snap
        today = date.fromisoformat(snap.today) if snap else datetime.now(core.CN_TZ).date()
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            s, e = self.custom_start, self.custom_end
            self.range_btn.set_state(f"{s:%Y-%m-%d} → {e:%Y-%m-%d}", True)
        else:
            s, e = self._effective_range(snap) if snap else (today, today)
            self.range_btn.set_state("日期范围", False)
        days = (e - s).days + 1
        hourly_day = single_day_iso(self.range_key, self.custom_start, self.custom_end,
                                    snap.today) if snap else ""
        empty_all = bool(snap and self.range_key == "all"
                         and not snap.daily_total and not snap.all_daily_by_session)
        if empty_all:
            self.range_note.setText("当前暂无用量数据")
            self.range_btn.setToolTip("当前暂无用量数据\n点击打开日历选择任意日期范围")
        else:
            suffix = " · 按小时" if hourly_day else ""
            self.range_note.setText(
                f"当前区间 {s:%Y-%m-%d} → {e:%Y-%m-%d} · {days} 天{suffix}" if snap else "")
            self.range_btn.setToolTip(
                f"当前区间：{s:%Y-%m-%d} 至 {e:%Y-%m-%d}（{days} 天{suffix}）\n"
                "点击打开日历选择任意日期范围")

    def open_range_popup(self):
        if not self.last_snap:
            self.toast("正在扫描本地会话，请稍后再选择日期范围")
            return
        old = self._range_popup
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                self._range_popup = None
        snap = self.last_snap
        start, end = self._effective_range(snap)
        popup = DateRangePopup(self, today=date.fromisoformat(snap.today),
                               start=start, end=end, min_date=MIN_RANGE_DATE)
        popup.applied.connect(self.apply_custom_range)
        popup.closed.connect(lambda p=popup: self._forget_range_popup(p))
        popup.adjustSize()
        btn = self.range_btn
        anchor = btn.mapToGlobal(QPoint(0, btn.height() + 6))
        scr = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        avail = scr.availableGeometry()
        pw, ph = popup.width(), popup.height()
        x = min(max(anchor.x(), avail.left() + 8), max(avail.left() + 8, avail.right() - pw - 8))
        y = anchor.y()
        if y + ph > avail.bottom() - 8:
            y = btn.mapToGlobal(QPoint(0, 0)).y() - ph - 6
        y = max(avail.top() + 8, y)
        popup.move(x, y)
        self._range_popup = popup
        popup.show()
        popup.activateWindow()
        popup.setFocus()

    def _forget_range_popup(self, popup):
        if self._range_popup is popup:
            self._range_popup = None
        popup.deleteLater()

    def apply_custom_range(self, start: date, end: date):
        """应用自定义日期范围（含首尾，北京时间自然日）。"""
        today = date.fromisoformat(self.last_snap.today) if self.last_snap \
            else datetime.now(core.CN_TZ).date()
        start, end = clamp_range(start, end, today)
        self.custom_start, self.custom_end = start, end
        self.range_key = "custom"
        self.range_seg.clear()
        self._sync_range_controls()
        if self.last_snap:
            self.on_snapshot((self.last_snap, self.scanner.round_no), keep_prev=True)
        unit = "，按小时展示" if start == end else ""
        self.toast(f"已切换日期范围：{start:%Y-%m-%d} → {end:%Y-%m-%d}"
                   f"（{(end - start).days + 1} 天{unit}）", 4000)

    def on_metric_changed(self, key: str):
        self.metric_key = key
        color, style = METRIC_STYLE[key]
        self.chart._color = QColor(color)
        self.chart._style = style
        self.chart.update()
        if self.last_snap:
            # KPI 第一张卡会随指标切换，必须一起重算，不能只重画图
            self._refresh_all()

    def filters_changed(self):
        a = self.ctx.args
        a.peak = {"按时间自动": "auto", "全部按高峰": "all",
                  "全部按闲时": "off"}[self.peak.currentText()]
        m = self.scope.currentText()
        a.all_models = (m == "未定价模型按 Flash 估算")
        a.include_pro = False
        self.ctx.excluded_active = set(self.ctx.active_ids) if self.exclude.isChecked() else set()
        if hasattr(self, "scanner"):
            self.scanner.nudge()

    def toggle_topmost(self):
        on = self.pin_btn.isChecked()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.show()

    def interval_changed(self):
        if not hasattr(self, "scanner"):
            return
        try:
            self.scanner.interval = float(self.interval_box.currentText().rstrip("s"))
        except (ValueError, TypeError):
            self.scanner.interval = 3.0
        if not self.scanner.paused:
            self.live_text.setText(f"实时刷新 · {self.scanner.interval:g}s")
        self.scanner.nudge()

    def toggle_pause(self):
        self.scanner.paused = not self.scanner.paused
        paused = self.scanner.paused
        self.pause_btn.setText("继续" if paused else "暂停")
        self.pause_btn.setChecked(paused)
        self.live_pill.setProperty("paused", paused)
        self.live_text.setProperty("paused", paused)
        for w in (self.live_pill, self.live_text):
            w.style().unpolish(w)
            w.style().polish(w)
        self.live_text.setText("已暂停" if paused else f"实时刷新 · {self.scanner.interval:g}s")
        self.dot.set_color("#FFB042" if paused else GREEN)
        self.dot.set_active(not paused)
        self.scanner.nudge()

    # ---------- 数据
    def _day_keys(self, snap, rng: str) -> list[str]:
        today = date.fromisoformat(snap.today)
        if rng == "custom":
            if not (self.custom_start and self.custom_end):
                return []
            return day_span(self.custom_start, self.custom_end)
        if rng == "7d":
            start = today - timedelta(days=6)
        elif rng == "30d":
            start = today - timedelta(days=29)
        else:
            source = ((getattr(snap, "model_daily_total", None) or {})
                      .get(self.model_filter, {}) if self.model_filter else snap.daily_total)
            days = sorted(source)
            if not days:
                return []
            start = date.fromisoformat(days[0])
        return day_span(start, today)

    def _hourly_day(self, snap) -> str:
        """当前视图聚焦的单日（今天预设或自定义单日）；多日区间返回空串。"""
        return single_day_iso(self.range_key, self.custom_start, self.custom_end, snap.today)

    def _range_source(self, snap):
        """返回 (总桶映射, 会话桶映射, keys, 是否按小时)；模型视图下取该模型留档的显示桶。"""
        mf = self.model_filter
        day = self._hourly_day(snap)
        if day:
            if mf:
                raw_total = ((getattr(snap, "model_hourly_by_day", None) or {})
                             .get(mf) or {}).get(day, {})
                raw_by = (getattr(snap, "model_hourly_by_session_day", None) or {}).get(mf) or {}
                by_sid = {sid: view_buckets(days[day])
                          for sid, days in raw_by.items() if day in days}
                return view_buckets(raw_total), by_sid, list(range(24)), True
            total, by_sid, _ = hourly_view(snap, day)
            return total, by_sid, list(range(24)), True
        keys = self._day_keys(snap, self.range_key)
        if mf:
            raw_total = ((getattr(snap, "model_daily_total", None) or {}).get(mf) or {})
            raw_by = (getattr(snap, "model_daily_by_session", None) or {}).get(mf) or {}
            return (view_buckets(raw_total),
                    {sid: view_buckets(days) for sid, days in raw_by.items()},
                    keys, False)
        return snap.daily_total, snap.daily_by_session, keys, False

    def _range_rows(self, snap) -> list[dict]:
        if self.model_filter:
            return self._model_range_rows(snap, self.model_filter)
        if self.range_key == "all":
            out = []
            for s in snap.rows:
                row = dict(s)
                row["_subs"] = snap.subagents.get(s["sid"], [])
                row["sub_in_range"] = s["subagents"]
                out.append(row)
            return out
        _, by_sid, keys, hourly = self._range_source(snap)
        day = self._hourly_day(snap) if hourly else ""
        dates = [day] if hourly else keys
        all_map = hourly_view(snap, day)[2] if hourly else snap.all_daily_by_session
        out = []
        for s in snap.rows:
            sid = s["sid"]
            bmap = by_sid.get(sid, {})
            amap = all_map.get(sid, {})
            b = sum_buckets(bmap, bucket_keys(bmap, keys, hourly))
            akeys = bucket_keys(amap, keys, hourly)
            counts, toks = sum_all_models(amap, akeys)
            if not b["requests"] and not counts:
                continue
            row = dict(s)
            row.update(b)
            row["peak_requests"] = b["peak"]
            row["offpeak_requests"] = b["offpeak"]
            row["all_models"] = counts
            row["model_tokens"] = toks
            row["all_requests"] = sum(counts.values())
            row["all_tokens"] = sum(toks.values())
            row["credit"], row["credit_records"], row["no_credit_records"] = \
                sum_credits(amap, akeys)
            # 未定价模型按当前区间内的计数重算，不能沿用快照全量计数
            unpriced_all = set(s.get("unpriced") or {})
            row["unpriced"] = Counter({m: n for m, n in counts.items()
                                       if m in unpriced_all and n})
            sub_list = sub_stats_in_range(snap, sid, dates)
            row["_subs"] = sub_list
            row["sub_in_range"] = len(sub_list)
            row["sub_requests"] = sum(a["requests"] for a in sub_list)
            row["sub_tokens"] = sum(a["total"] for a in sub_list)
            row["sub_cost"] = sum(a["cost"] for a in sub_list)
            out.append(row)
        return out

    def _model_range_rows(self, snap, mf: str) -> list[dict]:
        """模型视图下的任务表行：该模型在当前区间内的全部用量 + 已计价费用。"""
        day = self._hourly_day(snap)
        base_by_sid = {s["sid"]: s for s in snap.rows}
        if day:
            raw_by = ((getattr(snap, "model_hourly_by_session_day", None) or {})
                      .get(mf) or {})
            raw_map = {sid: days[day] for sid, days in raw_by.items() if day in days}
            keys_for = {sid: list(range(24)) for sid in raw_map}
            dates_for = {sid: [day] for sid in raw_map}
        else:
            raw_map = (getattr(snap, "model_daily_by_session", None) or {}).get(mf) or {}
            if self.range_key == "all":
                keys_for = {sid: sorted(days) for sid, days in raw_map.items()}
            else:
                keys = self._day_keys(snap, self.range_key)
                keys_for = {sid: keys for sid in raw_map}
            dates_for = keys_for
        out = []
        for sid, raw_days in raw_map.items():
            base = base_by_sid.get(sid)
            if base is None:
                continue
            keys = keys_for[sid]
            raw = sum_model_buckets(raw_days, keys)
            if not raw["all_requests"]:
                continue
            agg = sum_model_buckets(view_buckets(raw_days), keys)
            row = dict(base)
            for k in ("requests", "prompt", "hit", "miss", "output", "total",
                      "cost", "cost_wb", "cost_api", "tokens_wb", "tokens_api",
                      "tokens_local"):
                row[k] = agg[k]
            row["peak_requests"] = agg["peak"]
            row["offpeak_requests"] = agg["offpeak"]
            row["credit"] = agg["credit"]
            row["credit_records"] = agg["credit_recs"]
            row["no_credit_records"] = agg["no_credit"]
            all_req = raw["all_requests"]
            priced_req = raw["requests"]
            unpriced_n = max(0, all_req - priced_req)
            row["models"] = Counter({mf: agg["requests"]})
            row["all_models"] = Counter({mf: all_req})
            row["model_tokens"] = Counter({mf: raw["all_tokens"]})
            row["all_requests"] = all_req
            row["all_tokens"] = raw["all_tokens"]
            row["priced_requests"] = priced_req
            row["unpriced"] = Counter({mf: unpriced_n}) if unpriced_n else Counter()
            row["estimated"] = Counter({mf: raw["estimated"]}) if raw["estimated"] else Counter()
            sub_list = sub_model_stats_in_range(snap, mf, sid, dates_for[sid])
            row["_subs"] = sub_list
            row["sub_in_range"] = len(sub_list)
            row["sub_requests"] = sum(a["requests"] for a in sub_list)
            row["sub_tokens"] = sum(a["total"] for a in sub_list)
            row["sub_cost"] = sum(a["cost"] for a in sub_list)
            out.append(row)
        return out

    def on_snapshot(self, payload, keep_prev: bool = False):
        snap, round_no = payload
        if not keep_prev:
            self.prev_snap = self.last_snap
        self.last_snap = snap
        self._refresh_all()
        for dlg in list(self.details.values()):
            try:
                dlg.set_snapshot(snap)
            except Exception:
                pass
        pw = self._price_window
        if pw is not None:
            try:
                pw.set_snapshot(snap)
            except Exception:
                pass
        if not keep_prev:
            now = datetime.fromtimestamp(snap.scanned_at, core.CN_TZ).strftime("%H:%M:%S")
            extra = " · 未定价按 Flash 估算" if self.ctx.args.all_models else ""
            self.status.setText(
                f"第 {round_no} 次刷新 · {now} · 扫描 {snap.elapsed:.2f}s · "
                f"{snap.files} 个会话 + {snap.sub_files} 个子 agent / "
                f"{snap.usage_records:,} 条用量记录 · "
                f"{self._price_short()}{extra}"
            )
            self._base_status = self.status.text()

    def _refresh_details(self):
        for dlg in list(self.details.values()):
            try:
                dlg.set_snapshot(self.last_snap)
            except Exception:
                pass

    def _refresh_all(self):
        snap = self.last_snap
        if not snap:
            return
        self._sync_model_options(snap)
        self._sync_range_controls()
        total_map, _, keys, hourly = self._range_source(snap)
        agg = sum_buckets(total_map, keys)
        self.rows = self._range_rows(snap)
        self._refresh_kpi(agg, self._other_totals(self.rows))
        self._refresh_chart(snap)
        self.redraw_table()

    def _other_totals(self, rows: list[dict]) -> tuple[int, int]:
        """未定价模型（不计入 KPI 主值）的请求数与 token 数。

        模型视图下主值已包含该模型全部记录（含未定价），故不再另计。
        """
        if self.model_filter:
            return 0, 0
        req = tok = 0
        for s in rows:
            toks = s.get("model_tokens") or {}
            for m, n in (s.get("unpriced") or {}).items():
                req += n
                tok += toks.get(m, 0)
        return req, tok

    def _range_label(self) -> str:
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return compact_span(self.custom_start, self.custom_end)
        return {"today": "今天", "7d": "近 7 天", "30d": "近 30 天",
                "all": "全部"}.get(self.range_key, "全部")

    def _refresh_kpi(self, agg: dict, other: tuple[int, int] = (0, 0)):
        req = agg["requests"]
        tokens = agg["total"]
        hit_rate = 100 * agg["hit"] / agg["prompt"] if agg["prompt"] else 0.0
        other_req, other_tok = other
        shown = agg[COST_FIELDS[self.cost_scope]]
        cost_sub = (f"{self._range_label()} · 平台 {agg['cost_wb']:.2f}"
                    f" · 自付 {agg['cost_api']:.2f}")
        if agg.get("tokens_local"):
            cost_sub += " · 本地 ¥0"
        unpriced_model = bool(self.model_filter) and any(r.get("unpriced") for r in self.rows)
        if unpriced_model:
            cost_sub += " · 未定价，不折算"
        self.kpi_cost.set_value(fmt_money(shown), "CNY", cost_sub)
        credits = agg["credit"]
        if credits:
            money_per_100 = agg["cost_wb"] / credits * 100
            if unpriced_model and agg["cost_wb"] <= 0:
                money_per_100 = None
            self.kpi_eff.set_values(agg["tokens_wb"] / credits * 100, money_per_100)
        else:
            self.kpi_eff.set_values(None, None)
        req_sub = f"峰 {fmt_int(agg['peak'])} · 闲 {fmt_int(agg['offpeak'])}"
        if other_req:
            req_sub += f" · 另 {fmt_int(other_req)} 次未定价"
        self.kpi_req.set_value(fmt_int(req), "次", req_sub)
        tok_sub = f"输入 {fmt_tokens(agg['prompt'])} · 输出 {fmt_tokens(agg['output'])}"
        if other_tok:
            tok_sub += f" · 另 {fmt_tokens(other_tok)} 未定价"
        if agg.get("tokens_local"):
            tok_sub += f" · 其中本地部署 {fmt_tokens(agg['tokens_local'])}"
        self.kpi_tokens.set_value(fmt_tokens(tokens), "", tok_sub)
        self.kpi_hit.set_value(f"{hit_rate:.2f}%", "命中率",
                               f"命中 {fmt_tokens(agg['hit'])} · 未命中 {fmt_tokens(agg['miss'])}")
        credit_sub = f"{self._range_label()}累计 · 平台实际扣减"
        if agg.get("no_credit"):
            credit_sub += f" · {agg['no_credit']:,} 条无记录"
        if agg.get("credit_recs"):
            mark = "*" if agg.get("no_credit") else ""
            self.kpi_credit.set_value(f"{agg['credit']:,.1f}{mark}", "积分", credit_sub)
        else:
            self.kpi_credit.set_value("—", "积分",
                                      f"{agg['no_credit']:,} 条记录无积分数据"
                                      if agg.get("no_credit") else "该范围无用量")

    def _metric_meta(self):
        """(图表标题, 标题区数值格式, 悬停数值格式)"""
        return {
            "cost": ("消费金额（CNY）", lambda v: f"¥{v:,.2f}", lambda v: f"¥{v:,.2f}"),
            "requests": ("API 请求次数", lambda v: f"{v:,.0f}", lambda v: f"{v:,.0f} 次"),
            "tokens": ("Tokens", lambda v: fmt_tokens(v),
                       lambda v: f"{fmt_tokens(v)} tokens"),
            "credits": ("积分消耗", lambda v: f"{v:,.1f}", lambda v: f"{v:,.1f} 积分"),
        }[self.metric_key]

    def _metric_value(self, b: dict):
        metric = self.metric_key
        if metric == "cost":
            return b.get(COST_FIELDS[self.cost_scope], 0.0)
        if metric == "requests":
            return b["requests"]
        if metric == "credits":
            return b.get("credit") or 0.0
        return b["total"]

    def _refresh_chart(self, snap):
        total_map, _, keys, hourly = self._range_source(snap)
        day_iso = self._hourly_day(snap) if hourly else ""
        title, head_fmt, tip_fmt = self._metric_meta()
        self.chart_title.setText(title)
        pts, unit, ngroups = build_points(
            total_map, keys, hourly, day_iso,
            self._metric_value, credit_note=(self.metric_key == "credits"))
        agg = sum_buckets(total_map, keys)
        cost_value = agg[COST_FIELDS[self.cost_scope]]
        value = {"cost": cost_value, "requests": agg["requests"],
                 "tokens": agg["total"], "credits": agg["credit"]}[self.metric_key]
        self.chart_total.setText(head_fmt(value))
        if hourly:
            meta = f"· 按小时（{day_iso[5:]}）"
        else:
            meta = f"· {CHART_UNIT_TEXT[unit]} · {unit_span_text(unit, len(keys), ngroups)}"
        empty = "当前时间范围内暂无数据"
        if self.model_filter:
            meta += f" · 模型 {self.model_filter}"
            unpriced_model = any(r.get("unpriced") for r in self.rows)
            if not agg["requests"]:
                empty = f"模型 {self.model_filter} 在当前时间范围内暂无数据"
            elif unpriced_model and self.metric_key == "cost":
                empty = f"模型 {self.model_filter} 未定价，仅统计用量与积分，不折算金额"
        self.chart_meta.setText(meta)
        color, _ = METRIC_STYLE[self.metric_key]
        self.chart._color = QColor(color)
        self.chart.set_data(pts, tip_fmt=tip_fmt, empty=empty)

    # ---------- 表格
    def sort_by(self, col: int):
        key = self.SORTS[col] if col < len(self.SORTS) else None
        if key is None:
            return
        if self.sort_key == key:
            self.sort_rev = not self.sort_rev
        else:
            self.sort_key, self.sort_rev = key, key not in ("title", "model")
        self.redraw_table()

    def _sync_headers(self):
        labels = []
        for head, key in zip(self.HEADS, self.SORTS):
            if key is not None and key == self.sort_key:
                head = head + (" ↓" if self.sort_rev else " ↑")
            labels.append(head)
        self.table.setHorizontalHeaderLabels(labels)
        for i in range(len(labels)):
            item = self.table.horizontalHeaderItem(i)
            if item is None:
                continue
            if i in (0, 1, 2):
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            elif i in (3, 4):
                item.setTextAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
            else:
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def redraw_table(self):
        if not self.last_snap:
            return
        kw = self.search.text().strip().lower()
        rows = [s for s in self.rows if not kw or kw in s["title"].lower()]
        k = self.sort_key
        if k == "hit":
            rows.sort(key=lambda s: s["hit"] / s["prompt"] if s["prompt"] else 0,
                      reverse=self.sort_rev)
        elif k == "model":
            rows.sort(key=lambda s: model_info(s)[0], reverse=self.sort_rev)
        elif k == "title":
            rows.sort(key=lambda s: s["title"], reverse=self.sort_rev)
        elif k == "cost":
            field = COST_FIELDS[self.cost_scope]
            rows.sort(key=lambda s: s.get(field, 0.0), reverse=self.sort_rev)
        elif k == "subagents":
            rows.sort(key=lambda s: s.get("sub_in_range", s.get("subagents", 0)),
                      reverse=self.sort_rev)
        else:
            rows.sort(key=lambda s: s.get(k, 0), reverse=self.sort_rev)

        spark_days = self._spark_days()
        cost_field = COST_FIELDS[self.cost_scope]
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for i, s in enumerate(rows):
            rate = 100 * s["hit"] / s["prompt"] if s["prompt"] else 0.0
            primary, others, items = model_info(s)
            model_text = short_model(primary)
            if len(items) > 1:
                model_text += f" +{len(items) - 1}"
            subs = int(s.get("sub_in_range", s.get("subagents", 0)) or 0)
            unbilled = (s.get("priced_requests", s["requests"]) == 0
                        and s.get("all_requests", 0) > 0)
            row_cost = s.get(cost_field, 0.0)
            cost_text = "未定价" if unbilled else f"{row_cost:.4f}"
            if s.get("credit_records"):
                credit_text = f"{s['credit']:,.1f}"
                if s.get("no_credit_records"):
                    credit_text += "*"
            else:
                credit_text = "—"
            vals = [str(i + 1), s["title"], model_text, str(subs) if subs else "—", "",
                    fmt_int(s["requests"]), fmt_tokens(s["prompt"]), f"{rate:.2f}%",
                    fmt_tokens(s["output"]), fmt_tokens(s["total"]), credit_text, cost_text]
            for j, v in enumerate(vals):
                item = self.table.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(i, j, item)
                item.setText(v)
                item.setData(Qt.UserRole, s["sid"] if j == 0 else None)
                if j == 1:
                    item.setForeground(QColor(TEXT))
                    item.setToolTip(s["title"])
                elif j == 2:
                    item.setForeground(QColor(ORANGE_2 if others else MUTED))
                    item.setToolTip(model_tooltip(s))
                elif j == 3:
                    item.setForeground(QColor("#8FB6FF" if subs else MUTED))
                    item.setToolTip(self._subs_tooltip(s) if subs else "该区间没有子 agent")
                elif j == 10:
                    item.setForeground(QColor(VIOLET))
                    if s.get("credit_records"):
                        tip = f"积分 {s['credit']:,.2f}"
                        if s.get("no_credit_records"):
                            tip += f" · {s['no_credit_records']:,} 条记录没有积分数据（未计入）"
                    else:
                        tip = "没有积分记录：该会话的日志不含 credit 字段"
                    item.setToolTip(tip)
                elif j == 11:
                    item.setForeground(QColor("#C08A4A" if unbilled else ORANGE_2))
                    if unbilled:
                        item.setToolTip(f"该会话只用了未定价模型，共 {s['all_requests']:,} 次请求 / "
                                        f"{fmt_tokens(s['all_tokens'])} tokens，未折算费用")
                else:
                    item.setForeground(QColor(TEXT_2))
                if j >= 5:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                elif j == 3:
                    item.setTextAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
                elif j == 2:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            spark = self.table.item(i, 4)
            if spark is None:
                spark = QTableWidgetItem()
                self.table.setItem(i, 4, spark)
            spark.setData(Qt.UserRole, [d[1] for d in spark_days.get(s["sid"], [])])
        self.table.setUpdatesEnabled(True)
        self.view_rows = rows
        self._sync_headers()
        other_n = sum(1 for s in rows if model_info(s)[1])
        hint = f"{len(rows)} 个任务 · {self._range_label()}"
        if self.model_filter:
            hint = f"{len(rows)} 个任务 · {self._range_label()} · 模型 {self.model_filter}"
        if self.last_snap and self._hourly_day(self.last_snap):
            hint += " · 按小时"
        if other_n and not self.model_filter:
            hint += f" · {other_n} 个含未定价模型"
        sub_n = sum(int(s.get("sub_in_range", 0) or 0) for s in rows)
        if sub_n:
            hint += f" · {sub_n} 个子 agent"
        self.table_hint.setText(hint)

    def _subs_tooltip(self, row: dict) -> str:
        subs = row.get("_subs") or []
        if not subs:
            return "—"
        field = COST_FIELDS[self.cost_scope]
        lines = []
        for a in sorted(subs, key=lambda x: -x["total"])[:8]:
            lines.append(f"{a['title']} · {a['requests']:,} 次 · "
                         f"{fmt_tokens(a['total'])} tokens · ¥{a.get(field, 0.0):.4f}")
        if len(subs) > 8:
            lines.append(f"… 另有 {len(subs) - 8} 个")
        return "\n".join(lines)

    def _spark_days(self) -> dict:
        """每个任务最近 7 个自然日的消费，用于表格迷你柱。"""
        snap = self.last_snap
        if not snap:
            return {}
        today = date.fromisoformat(snap.today)
        keys = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
        field = COST_FIELDS[self.cost_scope]
        source = (((getattr(snap, "model_daily_by_session", None) or {})
                   .get(self.model_filter, {})) if self.model_filter
                  else snap.daily_by_session)
        out = {}
        for s in self.rows:
            buckets = source.get(s["sid"], {})
            out[s["sid"]] = [(k, buckets.get(k, {}).get(field, 0.0)) for k in keys]
        return out

    def _cell_clicked(self, row: int, col: int):
        if row < 0 or row >= len(self.view_rows):
            return
        self.open_detail(self.view_rows[row])

    def open_detail(self, s):
        sid = s["sid"]
        dlg = self.details.get(sid)
        if dlg is None:
            dlg = DetailWindow(self, sid, s["title"])
            dlg.closed.connect(lambda k=sid: self.details.pop(k, None))
            offset = 40 + 26 * len(self.details)
            scr = QApplication.primaryScreen().availableGeometry()
            x = min(self.x() + offset, scr.right() - dlg.width() - 12)
            y = min(self.y() + offset, scr.bottom() - dlg.height() - 12)
            dlg.move(max(scr.left() + 8, x), max(scr.top() + 8, y))
            self.details[sid] = dlg
        dlg.set_snapshot(self.last_snap)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def open_detail_by_title(self, keyword: str) -> bool:
        if not self.last_snap or not keyword:
            return False
        row = next((x for x in self.last_snap.rows if keyword in x["title"]), None)
        if row:
            self.open_detail(row)
            return True
        return False

    # ---------- 导出
    def export(self, kind: str):
        if not self.last_snap:
            return
        start, end = self._effective_range(self.last_snap)
        tag = f"{start:%Y%m%d}-{end:%Y%m%d}_" if self.range_key != "all" else ""
        path, _ = QFileDialog.getSaveFileName(
            self, "导出当前范围数据",
            f"token_cost_{tag}{datetime.now().strftime('%Y%m%d_%H%M%S')}.{kind}",
            f"{kind.upper()} 文件 (*.{kind})",
        )
        if not path:
            return
        self.export_to(kind, path)

    def export_to(self, kind: str, path: str) -> list[str]:
        """按当前时间范围重新采集并导出，保证导出内容与界面口径一致。"""
        snap = self.last_snap
        if not snap:
            return []
        a = copy.copy(self.ctx.args)
        a.csv = path if kind == "csv" else ""
        a.json = path if kind == "json" else ""
        a.model_filter = self.model_filter
        since = until = None
        if self.range_key != "all":
            since, until = self._effective_range(snap)
        export_ctx = replace(self.ctx, args=a, since=since, until=until)
        filtered = core.collect(export_ctx)
        msgs = core.export_files(export_ctx, filtered, quiet=True)
        if any(m.startswith("[错误]") for m in msgs):
            QMessageBox.critical(self, "导出失败", "\n".join(msgs))
        else:
            span = f"{since:%Y-%m-%d} → {until:%Y-%m-%d}" if since and until else "全部"
            if self.model_filter:
                span += f" · 模型 {self.model_filter}"
            self.toast(f"已导出（{span}）→ {path}")
        return msgs

    def toast(self, text: str, ms: int = 6000):
        self.status.setText(text)
        self._toast_timer.start(ms)

    def _restore_status(self):
        if hasattr(self, "_base_status"):
            self.status.setText(self._base_status)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()

    def closeEvent(self, event):
        try:
            if self._range_popup is not None:
                self._range_popup.close()
                self._range_popup = None
        except RuntimeError:
            self._range_popup = None
        try:
            if self._price_updater is not None:
                # 更新线程总体超时 ≤ timeout+5 秒；绝不 terminate（会卡死在 Python 锁内），
                # 极端情况下脱离父对象并保留引用，避免随窗口销毁仍在运行的 QThread
                if self._price_updater.isRunning() and not self._price_updater.wait(25000):
                    self._price_updater.setParent(None)
                    _RETIRED_UPDATERS.append(self._price_updater)
                self._price_updater = None
            pw = self._price_window
            if pw is not None:
                pw.close()
                self._price_window = None
            for d in list(self.details.values()):
                d.close()
            self.scanner.stop()
            self.scanner.wait(1500)
        except Exception:
            pass
        event.accept()


# ---------------------------------------------------------------- 任务详情窗口
class DetailWindow(QDialog):
    closed = Signal(str)

    def __init__(self, parent, sid: str, title: str):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.sid = sid
        self.title_text = title
        self.snap = None
        self.range_key = getattr(parent, "range_key", "today")
        self.custom_start = getattr(parent, "custom_start", None)
        self.custom_end = getattr(parent, "custom_end", None)
        if self.range_key == "custom" and not (self.custom_start and self.custom_end):
            self.range_key = "today"
        self._range_popup = None
        self.metric_key = "cost"
        self._drag = None
        self._init_done = False
        self.mode = "daily"
        self.args = parent.ctx.args if getattr(parent, "ctx", None) else None
        self._chip_sig: tuple = ()
        self.setObjectName("root")
        self.setWindowTitle(f"任务图表 · {title}")
        scr = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1040, scr.width() - 60), min(880, scr.height() - 60))
        self.setMinimumSize(860, 700)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("root")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 12)
        lay.setSpacing(12)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.range_seg = Segmented(RANGES, self.range_key)
        self.range_seg.changed.connect(self._on_range)
        row.addWidget(self.range_seg)
        self.range_btn = DateRangeButton()
        self.range_btn.clicked.connect(lambda *_: self.open_range_popup())
        row.addWidget(self.range_btn)
        self.range_meta = QLabel("")
        self.range_meta.setObjectName("hint")
        row.addWidget(self.range_meta)
        row.addStretch(1)
        self.session_label = QLabel(f"会话 ID · {sid[:8]}…{sid[-4:]}")
        self.session_label.setObjectName("hint")
        row.addWidget(self.session_label)
        lay.addLayout(row)

        krow = QHBoxLayout()
        krow.setSpacing(10)
        self.owner = parent
        self.k_cost = KpiCard("消费金额", ORANGE, compact=True)
        self.dscope_btn = QPushButton("全部")
        self.dscope_btn.setObjectName("miniToggle")
        self.dscope_btn.setFixedHeight(18)
        self.dscope_btn.setCursor(Qt.PointingHandCursor)
        self.dscope_btn.setToolTip("切换金额口径：全部调用（平台 + 自付 API）/ 仅平台 / 仅自付 API")
        self.dscope_btn.clicked.connect(lambda: self.owner.toggle_cost_scope())
        self.k_cost.add_accessory(self.dscope_btn)
        self.k_req = KpiCard("API 请求次数", BLUE, compact=True)
        self.k_tokens = KpiCard("Tokens", SKY, compact=True)
        self.k_hit = KpiCard("缓存命中率", GREEN, compact=True)
        self.k_credit = KpiCard("积分", VIOLET, compact=True)
        for c in (self.k_cost, self.k_req, self.k_tokens, self.k_hit, self.k_credit):
            krow.addWidget(c, 1)
        lay.addLayout(krow)
        lay.addWidget(self._build_main_chart(), 5)
        lay.addLayout(self._build_sub_charts())
        lay.addWidget(self._build_table(), 4)

        foot = QHBoxLayout()
        note = QLabel("数据随主界面实时刷新 · 与主看板同源（北京时间）")
        note.setObjectName("hint")
        foot.addWidget(note)
        foot.addStretch(1)
        self.sub_note = QLabel("")
        self.sub_note.setObjectName("hint")
        foot.addWidget(self.sub_note)
        lay.addLayout(foot)
        outer.addWidget(body, 1)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("background: transparent;")
        self._grip = grip
        self._sync_range_controls()

    # ---- 头
    def _build_header(self):
        bar = QFrame()
        bar.setObjectName("titlebar")
        bar.setFixedHeight(54)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(10)
        self.title_label = ElidedLabel(self.title_text, TEXT, 13, QFont.DemiBold)
        lay.addWidget(self.title_label, 1)
        self.chip_box = QWidget()
        self.chip_box.setFixedHeight(22)
        self.chip_layout = QHBoxLayout(self.chip_box)
        self.chip_layout.setContentsMargins(0, 0, 0, 0)
        self.chip_layout.setSpacing(6)
        lay.addWidget(self.chip_box, 0, Qt.AlignVCenter)
        close = QPushButton("✕")
        close.setObjectName("winbtn")
        close.clicked.connect(lambda *_: self.close())
        lay.addWidget(close)
        bar.mousePressEvent = self._press
        bar.mouseMoveEvent = self._move
        bar.mouseReleaseEvent = self._release
        return bar

    def _press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _move(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def _release(self, e):
        self._drag = None

    # ---- 图表卡片
    def _build_main_chart(self):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(160)
        card.setMaximumHeight(400)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        lab = QLabel("消费金额（CNY）")
        lab.setObjectName("cardTitle")
        head.addWidget(lab)
        self.main_total = QLabel("¥0.00")
        self.main_total.setStyleSheet(
            f"color:{TEXT}; font-family:'{NUM}'; font-size:17px; font-weight:700;")
        head.addWidget(self.main_total)
        head.addStretch(1)
        lay.addLayout(head)
        self.main_chart = TimeSeriesChart(ORANGE, "bar")
        self.main_chart.setMinimumHeight(96)
        lay.addWidget(self.main_chart, 1)
        return card

    def _sub_card(self, title: str, color: str, style: str):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(130)
        card.setMaximumHeight(210)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 10)
        lay.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        lab = QLabel(title)
        lab.setObjectName("cardTitle")
        head.addWidget(lab)
        val = QLabel("0")
        val.setStyleSheet(
            f"color:{TEXT}; font-family:'{NUM}'; font-size:14px; font-weight:700;")
        head.addWidget(val)
        head.addStretch(1)
        lay.addLayout(head)
        chart = TimeSeriesChart(color, style)
        chart.setMinimumHeight(110)
        lay.addWidget(chart, 1)
        return card, val, chart

    def _build_sub_charts(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        c1, self.req_val, self.req_chart = self._sub_card("API 请求次数", BLUE, "area")
        c2, self.tok_val, self.tok_chart = self._sub_card("Tokens", SKY, "bar")
        row.addWidget(c1, 1)
        row.addWidget(c2, 1)
        return row

    def _build_table(self):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(110)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setContentsMargins(8, 0, 8, 0)
        self.detail_table_title = QLabel("分时明细")
        self.detail_table_title.setObjectName("sectionTitle")
        head.addWidget(self.detail_table_title)
        head.addStretch(1)
        self.mode_seg = Segmented([("daily", "逐日明细"), ("agents", "子 agent")])
        self.mode_seg.changed.connect(self._on_mode)
        self.mode_seg.setVisible(False)
        head.addWidget(self.mode_seg)
        lay.addLayout(head)

        self.tbl = SessionTable(0, 6)
        self.tbl.setHorizontalHeaderLabels(
            ["时间", "请求", "输入", "输出", "总 Token", "费用 (CNY)"])
        for i in range(6):
            item = self.tbl.horizontalHeaderItem(i)
            if item is not None:
                item.setTextAlignment((Qt.AlignLeft if i == 0 else Qt.AlignRight)
                                      | Qt.AlignVCenter)
        hh = self.tbl.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setSectionResizeMode(QHeaderView.Stretch)
        self.tbl.verticalHeader().setDefaultSectionSize(28)
        lay.addWidget(self.tbl, 1)
        return card

    # ---- 数据
    def _on_range(self, key: str):
        self.range_key = key
        self.range_seg.set_value(key)
        self._sync_range_controls()
        if self.snap:
            self._refresh()

    def _model(self) -> str:
        """主看板当前模型视图（""=全部模型）；详情窗口跟随。"""
        return getattr(getattr(self, "owner", None), "model_filter", "") or ""

    def _session_days(self) -> list[str]:
        snap = self.snap
        if not snap:
            return []
        mf = self._model()
        if mf:
            return sorted(((getattr(snap, "model_daily_by_session", None) or {})
                           .get(mf, {})).get(self.sid, {}))
        return sorted(set(snap.daily_by_session.get(self.sid, {}))
                      | set(snap.all_daily_by_session.get(self.sid, {})))

    def _effective_range(self) -> tuple[date, date]:
        today = date.fromisoformat(self.snap.today) if self.snap else datetime.now(core.CN_TZ).date()
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return self.custom_start, self.custom_end
        if self.range_key not in {k for k, _ in RANGES}:
            return today, today
        days = self._session_days()
        earliest = date.fromisoformat(days[0]) if days else None
        return preset_bounds(today, self.range_key, earliest)

    def _sync_range_controls(self):
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            s, e = self.custom_start, self.custom_end
            self.range_btn.set_state(f"{s:%Y-%m-%d} → {e:%Y-%m-%d}", True)
        else:
            today = date.fromisoformat(self.snap.today) if self.snap else datetime.now(core.CN_TZ).date()
            s, e = self._effective_range() if self.snap else (today, today)
            self.range_btn.set_state("日期范围", False)
        days = (e - s).days + 1
        suffix = "，按小时" if self._hourly_day() else ""
        self.range_btn.setToolTip(
            f"当前区间：{s:%Y-%m-%d} 至 {e:%Y-%m-%d}（{days} 天{suffix}）\n"
            "点击打开日历选择该任务的任意日期范围")

    def open_range_popup(self):
        if not self.snap:
            return
        old = self._range_popup
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                self._range_popup = None
        start, end = self._effective_range()
        popup = DateRangePopup(self, today=date.fromisoformat(self.snap.today),
                               start=start, end=end, min_date=MIN_RANGE_DATE)
        popup.applied.connect(self.apply_custom_range)
        popup.closed.connect(lambda p=popup: self._forget_range_popup(p))
        popup.adjustSize()
        btn = self.range_btn
        anchor = btn.mapToGlobal(QPoint(0, btn.height() + 6))
        scr = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        avail = scr.availableGeometry()
        pw, ph = popup.width(), popup.height()
        x = min(max(anchor.x(), avail.left() + 8), max(avail.left() + 8, avail.right() - pw - 8))
        y = anchor.y()
        if y + ph > avail.bottom() - 8:
            y = btn.mapToGlobal(QPoint(0, 0)).y() - ph - 6
        y = max(avail.top() + 8, y)
        popup.move(x, y)
        self._range_popup = popup
        popup.show()
        popup.activateWindow()
        popup.setFocus()

    def _forget_range_popup(self, popup):
        if self._range_popup is popup:
            self._range_popup = None
        popup.deleteLater()

    def apply_custom_range(self, start: date, end: date):
        today = date.fromisoformat(self.snap.today) if self.snap \
            else datetime.now(core.CN_TZ).date()
        start, end = clamp_range(start, end, today)
        self.custom_start, self.custom_end = start, end
        self.range_key = "custom"
        self.range_seg.clear()
        self._sync_range_controls()
        if self.snap:
            self._refresh()

    def set_snapshot(self, snap):
        self.snap = snap
        if not self._init_done:
            self._init_done = True
            self._pick_default_range(snap)
        row = next((x for x in snap.rows if x["sid"] == self.sid), None)
        if row:
            if row["title"] != self.title_text:
                self.title_text = row["title"]
                self.title_label.setText(row["title"])
        self._sync_range_controls()
        self._refresh()

    def _pick_default_range(self, snap):
        """打开时若当前范围内没有这个任务的数据，自动退到有数据的范围。"""
        sid = self.sid
        today = date.fromisoformat(snap.today)
        mf = self._model()
        if mf:
            mdays = ((getattr(snap, "model_daily_by_session", None) or {})
                     .get(mf, {})).get(sid, {})
            mhours = ((getattr(snap, "model_hourly_by_session_day", None) or {})
                      .get(mf, {})).get(sid, {})
            if self.range_key == "all":
                has = bool(mdays)
            elif self.range_key == "today":
                has = bool(mhours.get(snap.today) or mdays.get(snap.today))
            else:
                if self.range_key == "custom" and self.custom_start and self.custom_end:
                    keys = day_span(self.custom_start, self.custom_end)
                elif self.range_key == "7d":
                    keys = day_span(today - timedelta(days=6), today)
                elif self.range_key == "30d":
                    keys = day_span(today - timedelta(days=29), today)
                else:
                    keys = []
                has = any(k in mdays for k in keys)
            if has:
                return
            days = sorted(mdays)
            if not days:
                return
            recent = [d for d in days if (today - date.fromisoformat(d)).days < 30]
            key = "30d" if recent else "all"
            self.range_key = key
            self.range_seg.set_value(key)
            return
        if self.range_key == "all":
            has = bool(self._session_days())
        elif self.range_key == "today":
            has = bool(snap.hourly_by_session.get(sid) or snap.all_hourly_by_session.get(sid)
                       or snap.daily_by_session.get(sid, {}).get(snap.today)
                       or snap.all_daily_by_session.get(sid, {}).get(snap.today))
        else:
            if self.range_key == "custom" and self.custom_start and self.custom_end:
                keys = day_span(self.custom_start, self.custom_end)
            elif self.range_key == "7d":
                keys = day_span(today - timedelta(days=6), today)
            elif self.range_key == "30d":
                keys = day_span(today - timedelta(days=29), today)
            else:
                keys = []
            has = any(snap.daily_by_session.get(sid, {}).get(k)
                      or snap.all_daily_by_session.get(sid, {}).get(k) for k in keys)
        if has:
            return
        days = self._session_days()
        if not days:
            return
        recent = [d for d in days if (today - date.fromisoformat(d)).days < 30]
        key = "30d" if recent else "all"
        self.range_key = key
        self.range_seg.set_value(key)

    def _hourly_day(self) -> str:
        """当前视图聚焦的单日（今天预设或自定义单日）；多日区间返回空串。"""
        snap = self.snap
        if not snap:
            return ""
        return single_day_iso(self.range_key, self.custom_start, self.custom_end, snap.today)

    def _source(self):
        snap = self.snap
        day = self._hourly_day()
        mf = self._model()
        if day:
            if mf:
                days_map = ((getattr(snap, "model_hourly_by_session_day", None) or {})
                            .get(mf, {})).get(self.sid, {})
                return days_map.get(day, {}), list(range(24)), True, day
            _, by_sid, _ = hourly_view(snap, day)
            return by_sid.get(self.sid, {}), list(range(24)), True, day
        today = date.fromisoformat(snap.today)
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            keys = day_span(self.custom_start, self.custom_end)
        else:
            if self.range_key == "7d":
                start = today - timedelta(days=6)
            elif self.range_key == "30d":
                start = today - timedelta(days=29)
            else:
                days = self._session_days()
                start = date.fromisoformat(days[0]) if days else today
            keys = day_span(start, today)
        if mf:
            return (((getattr(snap, "model_daily_by_session", None) or {})
                     .get(mf, {})).get(self.sid, {}), keys, False, "")
        return snap.daily_by_session.get(self.sid, {}), keys, False, ""

    def _refresh(self):
        if not self.snap:
            return
        self._sync_range_controls()
        buckets, keys, hourly, day_iso = self._source()
        mf = self._model()
        unpriced_model = False
        if mf:
            raw_buckets = buckets
            buckets = view_buckets(raw_buckets)
            magg = sum_model_buckets(raw_buckets, keys)
            all_req = magg["all_requests"]
            unpriced_model = all_req > magg["requests"]
            agg = sum_buckets(buckets, keys)
            all_sid_map = buckets
            counts = {mf: all_req} if all_req else {}
            toks = {mf: magg["all_tokens"]} if all_req else {}
            unpriced = {mf} if unpriced_model else set()
            other_req = 0
            other_tok = 0
        else:
            agg = sum_buckets(buckets, keys)
            if hourly:
                _, _, all_by_sid = hourly_view(self.snap, day_iso)
                all_sid_map = all_by_sid.get(self.sid, {})
            else:
                all_sid_map = self.snap.all_daily_by_session.get(self.sid, {})
            counts, toks = sum_all_models(all_sid_map, keys)
            row_info = next((x for x in self.snap.rows if x["sid"] == self.sid), None)
            unpriced = set((row_info or {}).get("unpriced") or {})
            other_req = sum(n for m, n in counts.items() if m in unpriced)
            other_tok = sum(toks.get(m, 0) for m in unpriced)
        scope = getattr(self.owner, "cost_scope", "all")
        field = COST_FIELDS[scope]
        shown_cost = agg[field]
        self.dscope_btn.setText(SCOPE_SHORT[scope])
        hit = 100 * agg["hit"] / agg["prompt"] if agg["prompt"] else 0.0
        self.k_cost.set_value(
            fmt_money(shown_cost), "CNY",
            f"{self._range_label()} · 平台 {agg['cost_wb']:.2f}"
            f" · 自付 {agg['cost_api']:.2f}")
        req_sub = f"平均 {agg['requests'] / max(1, len(keys)):.1f} / {'小时' if hourly else '天'}"
        if other_req:
            req_sub += f" · 另 {fmt_int(other_req)} 次未定价"
        self.k_req.set_value(fmt_int(agg["requests"]), "次", req_sub)
        tok_sub = f"输入 {fmt_tokens(agg['prompt'])} · 输出 {fmt_tokens(agg['output'])}"
        if other_tok:
            tok_sub += f" · 另 {fmt_tokens(other_tok)} 未定价"
        self.k_tokens.set_value(fmt_tokens(agg["total"]), "tokens", tok_sub)
        self.k_hit.set_value(f"{hit:.2f}%", "命中率",
                             f"命中 {fmt_tokens(agg['hit'])} · 未命中 {fmt_tokens(agg['miss'])}")
        cr, cr_recs, cr_miss = sum_credits(all_sid_map, keys)
        cr_sub = f"{self._range_label()}累计 · 平台扣减"
        if cr_miss:
            cr_sub += f" · {cr_miss:,} 条无记录"
        if cr_recs:
            self.k_credit.set_value(f"{cr:,.1f}", "积分*" if cr_miss else "积分", cr_sub)
        else:
            self.k_credit.set_value("—", "积分", cr_sub if cr_miss else "该范围无用量")

        cost_pts, unit, ngroups = build_points(
            buckets, keys, hourly, day_iso,
            lambda b: b.get(field, 0.0))
        req_pts, _, _ = build_points(buckets, keys, hourly, day_iso,
                                     lambda b: b["requests"])
        tok_pts, _, _ = build_points(buckets, keys, hourly, day_iso,
                                     lambda b: b["total"])
        if hourly:
            meta = f"· 按小时（{day_iso[5:]}）"
        else:
            meta = f"· {CHART_UNIT_TEXT[unit]} · {unit_span_text(unit, len(keys), ngroups)}"
        self.range_meta.setText(meta)
        empty = "该时间范围内没有这个任务的用量"
        short_empty = empty
        if mf and unpriced_model:
            empty = "该模型未定价，仅统计用量与积分，不折算金额"
            short_empty = "未定价模型仅统计用量"
        elif not agg["requests"] and counts:
            names = "、".join(short_model(m) for m, _ in
                             sorted(counts.items(), key=lambda kv: -kv[1])[:3])
            empty = f"该范围只有未定价模型（{names}），图表按计费口径为空"
            short_empty = f"仅含未定价模型（{names}）"
        self.main_chart.set_data(cost_pts, tip_fmt=lambda v: f"¥{v:,.2f}", empty=empty)
        self.req_chart.set_data(req_pts, tip_fmt=lambda v: f"{v:,.0f} 次", empty=short_empty)
        self.tok_chart.set_data(tok_pts, tip_fmt=lambda v: f"{fmt_tokens(v)} tokens",
                                empty=short_empty)
        self.main_total.setText(fmt_money(shown_cost))
        self.req_val.setText(f"{agg['requests']:,}")
        self.tok_val.setText(fmt_tokens(agg["total"]))

        self._render_chips(counts, toks, unpriced)

        if mf:
            if self.range_key == "all":
                dates = sorted(((getattr(self.snap, "model_daily_by_session", None) or {})
                                .get(mf, {})).get(self.sid, {}))
            else:
                dates = [day_iso] if hourly else keys
            shown = sub_model_stats_in_range(self.snap, mf, self.sid, dates)
        elif self.range_key == "all":
            shown = list(self.snap.subagents.get(self.sid, []))
        else:
            dates = [day_iso] if hourly else keys
            shown = sub_stats_in_range(self.snap, self.sid, dates)
        self.mode_seg.set_label("daily", "分时明细" if hourly else "逐日明细")
        self.mode_seg.setVisible(bool(shown))
        if shown:
            self.mode_seg.set_value(self.mode)
            self.mode_seg.set_label("agents", f"子 agent {len(shown)}")
            self.detail_table_title.setText("明细")
        else:
            self.mode = "daily"
            self.detail_table_title.setText("分时明细" if hourly else "逐日明细")
        if self.mode == "agents" and shown:
            self._fill_agents(shown)
        else:
            self._fill_daily(buckets, keys, hourly, day_iso, counts, all_sid_map)

        if shown:
            self.sub_note.setText(
                f"子 agent {len(shown)} 个 · 累计 {fmt_int(sum(a['requests'] for a in shown))} 次 · "
                f"{fmt_tokens(sum(a['total'] for a in shown))} tokens · "
                f"{fmt_money(sum(a.get(field, 0.0) for a in shown))}（已计入合计）")
        else:
            self.sub_note.setText("")

    def _on_mode(self, key: str):
        self.mode = key
        self._refresh()

    def _fill_daily(self, buckets, keys, hourly, day_iso, counts=None, all_buckets=None):
        all_buckets = all_buckets or {}
        field = COST_FIELDS[getattr(self.owner, "cost_scope", "all")]
        rows = []
        if hourly:
            scan = sorted(keys, reverse=True)
        else:
            lo, hi = (str(keys[0]), str(keys[-1])) if keys else ("", "")
            found = {str(k) for k in buckets if lo <= str(k) <= hi}
            found |= {str(k) for k in all_buckets if lo <= str(k) <= hi}
            scan = sorted(found, reverse=True)
        for k in scan:
            v = buckets.get(k) or {}
            a = all_buckets.get(k) or {}
            if v.get("requests") or a.get("requests") or a.get("credit"):
                rows.append((k, v, a))
        self._set_columns(["时间", "请求", "输入", "输出", "总 Token", "积分",
                           "费用 (CNY)"], left_cols=1)
        self.tbl.setRowCount(len(rows))
        for i, (k, v, a) in enumerate(rows):
            label = f"{day_iso} {k:02d}:00" if hourly else str(k)
            if a.get("credit_recs"):
                credit = f"{a.get('credit', 0):,.1f}"
                if a.get("no_credit"):
                    credit += "*"
            else:
                credit = "—"
            vals = [label, fmt_int(v.get("requests", 0)), fmt_tokens(v.get("prompt", 0)),
                    fmt_tokens(v.get("output", 0)), fmt_tokens(v.get("total", 0)),
                    credit, f"{v.get(field, 0.0):.4f}"]
            for j, val in enumerate(vals):
                item = self.tbl.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.tbl.setItem(i, j, item)
                item.setText(val)
                item.setForeground(QColor(TEXT if j == 0 else
                                          (VIOLET if j == 5 else
                                           (ORANGE_2 if j == 6 else TEXT_2))))
                if j:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if not rows and counts:
            names = "、".join(short_model(m) for m, _ in
                             sorted(counts.items(), key=lambda kv: -kv[1])[:3])
            self.tbl.empty_text = f"该范围只有未定价模型（{names}）"
        else:
            self.tbl.empty_text = "该时间范围内没有明细"

    def _fill_agents(self, subs):
        self._set_columns(["子 agent", "模型", "请求", "Tokens", "积分", "费用 (CNY)"],
                          left_cols=2, widths=[0, 130, 80, 100, 90, 100])
        field = COST_FIELDS[getattr(self.owner, "cost_scope", "all")]
        rows = sorted(subs, key=lambda a: -a["total"])
        self.tbl.setRowCount(len(rows))
        for i, a in enumerate(rows):
            models = ", ".join(short_model(m) for m, _ in
                               (a.get("all_models") or a["models"]).most_common(2)) or "—"
            credit = (f"{a['credit']:,.1f}" + ("*" if a.get("no_credit_records") else "")
                      if a.get("credit_records") else "—")
            vals = [a["title"], models, fmt_int(a["requests"]),
                    fmt_tokens(a["total"]), credit, f"{a.get(field, 0.0):.4f}"]
            for j, val in enumerate(vals):
                item = self.tbl.item(i, j)
                if item is None:
                    item = QTableWidgetItem()
                    self.tbl.setItem(i, j, item)
                item.setText(val)
                item.setForeground(QColor(TEXT if j == 0 else
                                          (VIOLET if j == 4 else
                                           (ORANGE_2 if j == 5 else TEXT_2))))
                item.setTextAlignment((Qt.AlignLeft if j < 2 else Qt.AlignRight)
                                      | Qt.AlignVCenter)
        self.tbl.empty_text = "这个会话没有子 agent"

    def _set_columns(self, heads: list[str], left_cols: int = 1,
                     widths: list[int] | None = None):
        if self.tbl.columnCount() == len(heads) and all(
                self.tbl.horizontalHeaderItem(i) is not None
                and self.tbl.horizontalHeaderItem(i).text() == heads[i]
                for i in range(len(heads))):
            return
        self.tbl.setColumnCount(len(heads))
        self.tbl.setHorizontalHeaderLabels(heads)
        for i in range(len(heads)):
            item = self.tbl.horizontalHeaderItem(i)
            if item is not None:
                item.setTextAlignment((Qt.AlignLeft if i < left_cols else Qt.AlignRight)
                                      | Qt.AlignVCenter)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Stretch)
        if widths:
            for i, w in enumerate(widths):
                if w:
                    hh.setSectionResizeMode(i, QHeaderView.Fixed)
                    self.tbl.setColumnWidth(i, w)

    def _render_chips(self, counts: dict, toks: dict, unpriced=()):
        unpriced_set = set(unpriced or ())
        sig = (tuple(sorted((m, n) for m, n in counts.items())),
               tuple(sorted(unpriced_set)),
               getattr(self.args, "all_models", False))
        if sig == self._chip_sig:
            return
        self._chip_sig = sig
        while self.chip_layout.count():
            item = self.chip_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()
        items = sorted(counts.items(), key=lambda kv: -kv[1])
        if not items:
            self.chip_box.setVisible(False)
            return
        self.chip_box.setVisible(True)
        for name, n in items[:4]:
            billed = name not in unpriced_set
            lab = QLabel(f"{short_model(name)} {n:,}")
            lab.setObjectName("chip" if billed else "chipWarn")
            lab.setFixedHeight(20)
            lab.setAlignment(Qt.AlignCenter)
            tip = f"{name} · {n:,} 次 · {fmt_tokens(toks.get(name, 0))} tokens"
            lab.setToolTip(tip if billed else tip + "（未定价，仅标注）")
            self.chip_layout.addWidget(lab)
        if len(items) > 4:
            more = QLabel(f"+{len(items) - 4}")
            more.setObjectName("chip")
            more.setFixedHeight(20)
            more.setAlignment(Qt.AlignCenter)
            more.setToolTip("\n".join(f"{m} · {n:,} 次" for m, n in items[4:]))
            self.chip_layout.addWidget(more)

    def _range_label(self):
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return compact_span(self.custom_start, self.custom_end)
        return {"today": "今天", "7d": "近 7 天", "30d": "近 30 天",
                "all": "全部"}.get(self.range_key, "全部")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()

    def closeEvent(self, event):
        try:
            if self._range_popup is not None:
                self._range_popup.close()
                self._range_popup = None
        except RuntimeError:
            self._range_popup = None
        self.closed.emit(self.sid)
        super().closeEvent(event)


# ---------------------------------------------------------------- 价格变化窗口
class PriceChangeWindow(QDialog):
    """价格变化：按日展示 100 积分折算金额（元/日，仅平台口径），支持自定义日期范围与多模型对比。

    口径：100 积分折算金额 = 当日平台折算金额 cost_wb ÷ 当日积分 × 100；
    当日无积分记录则留空（不补零、不连点）；自付 API 与本地部署不计入。
    """

    closed = Signal()

    MAX_COMPARE = 6

    def __init__(self, parent):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.owner = parent
        self.snap = None
        self.range_key = "30d"
        self.custom_start: date | None = None
        self.custom_end: date | None = None
        self.selected_models: list[str] = []   # 空 = 全部模型汇总口径
        self.compare_mode = False              # 「比较」按钮：点亮后点击模型为多选叠加
        self._eligible: list[str] = []
        self._overview: dict[str, dict] = {}
        self._chips: dict[str, QPushButton] = {}
        self._excluded_note = ""
        self._chip_sig: tuple | None = None
        self._trend_cache: dict = {}          # tuple(values) -> 趋势序列；数据未变不重复拟合
        self._range_popup = None
        self._report_window = None
        self._closed_sent = False
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._restore_live_note)
        self._drag = None
        self._init_range = False
        self.setObjectName("root")
        self.setWindowTitle("价格变化 · 100 积分折算金额")
        scr = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1240, scr.width() - 60), min(930, scr.height() - 50))
        self.setMinimumSize(1040, 760)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("root")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 12, 18, 10)
        lay.setSpacing(10)

        ctl = QHBoxLayout()
        ctl.setSpacing(8)
        lab = QLabel("时间维度")
        lab.setObjectName("hint")
        ctl.addWidget(lab)
        self.range_seg = Segmented(RANGES, self.range_key)
        self.range_seg.changed.connect(self._on_range)
        ctl.addWidget(self.range_seg)
        self.range_btn = DateRangeButton()
        self.range_btn.clicked.connect(lambda *_: self.open_range_popup())
        ctl.addWidget(self.range_btn)
        self.range_meta = QLabel("")
        self.range_meta.setObjectName("hint")
        ctl.addWidget(self.range_meta)
        ctl.addStretch(1)
        self.report_btn = QPushButton("生成使用报告")
        self.report_btn.setObjectName("primary")
        self.report_btn.setCursor(Qt.PointingHandCursor)
        self.report_btn.setFixedHeight(30)
        self.report_btn.setToolTip(
            "按当前日期范围立即统计并生成使用报告子窗口（模型偏好、单日之最、使用时长/时段等）；"
            "报告为点击时刻的数据快照，不随看板实时刷新")
        self.report_btn.clicked.connect(lambda *_: self.generate_usage_report())
        ctl.addWidget(self.report_btn)
        self.live_note = QLabel("随主看板实时刷新 · 只读本地数据")
        self.live_note.setObjectName("hint")
        ctl.addWidget(self.live_note)
        lay.addLayout(ctl)

        lay.addLayout(self._build_chip_row())
        lay.addLayout(self._build_kpis())
        lay.addWidget(self._build_hero(), 6)
        lay.addLayout(self._build_bottom(), 3)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        hint = QLabel("口径：100 积分折算金额 = 当日平台折算金额 ÷ 当日积分 × 100（"
                      "仅平台调用；自付 API / 本地部署不计入；当日无积分记录留空，不补零不连线）")
        hint.setObjectName("hint")
        foot.addWidget(hint)
        foot.addStretch(1)
        lay.addLayout(foot)
        outer.addWidget(body, 1)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("background: transparent;")
        self._grip = grip
        self._sync_range_controls()

    # ---------- 头
    def _build_header(self):
        bar = QFrame()
        bar.setObjectName("titlebar")
        bar.setFixedHeight(54)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(10)
        title = QLabel("价格变化 · 100 积分折算金额（元/日）")
        title.setObjectName("appname")
        lay.addWidget(title)
        sub = QLabel("按日 · 平台口径")
        sub.setObjectName("hint")
        lay.addWidget(sub, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        close = QPushButton("✕")
        close.setObjectName("winbtn")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(lambda *_: self.close())
        lay.addWidget(close)
        bar.mousePressEvent = self._press
        bar.mouseMoveEvent = self._move
        bar.mouseReleaseEvent = self._release
        return bar

    def _press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _move(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def _release(self, e):
        self._drag = None

    # ---------- 构建
    def _build_chip_row(self):
        box = QVBoxLayout()
        box.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        lab = QLabel("对比模型")
        lab.setObjectName("hint")
        head.addWidget(lab)
        self.chip_note = QLabel("")
        self.chip_note.setObjectName("hint")
        head.addWidget(self.chip_note)
        head.addStretch(1)
        box.addLayout(head)
        self.chip_host = FlowHost()
        self.chip_flow = self.chip_host.flow
        box.addWidget(self.chip_host)
        self.compare_btn = QPushButton("比较")
        self.compare_btn.setObjectName("modelChip")
        self.compare_btn.setCheckable(True)
        self.compare_btn.setCursor(Qt.PointingHandCursor)
        self.compare_btn.setToolTip(
            "比较模式：点亮后点击多个模型可叠加对比（最多 6 个）；"
            "未点亮时点击模型直接切换为单个模型（替换而不是追加）")
        self.compare_btn.clicked.connect(lambda *_: self._on_compare_clicked())
        self.chip_flow.addWidget(self.compare_btn)
        return box

    def _build_kpis(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        self.k_avg = KpiCard("区间平均 · 100 积分折算金额", ORANGE, compact=True)
        self.k_high = KpiCard("最高单日", GREEN, compact=True)
        self.k_low = KpiCard("最低单日", BLUE, compact=True)
        self.k_sum = KpiCard("区间平台折算金额", VIOLET, compact=True)
        for c in (self.k_avg, self.k_high, self.k_low, self.k_sum):
            row.addWidget(c, 1)
        return row

    def _build_hero(self):
        card = QFrame()
        card.setObjectName("heroCard")
        card.setMinimumHeight(280)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 14, 20, 12)
        lay.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("总览 · 100 积分折算金额")
        title.setObjectName("heroTitle")
        head.addWidget(title)
        self.hero_value = QLabel("—")
        self.hero_value.setObjectName("heroValue")
        head.addWidget(self.hero_value)
        self.hero_unit = QLabel("元/日（区间平均）")
        self.hero_unit.setObjectName("heroSub")
        head.addWidget(self.hero_unit, 0, Qt.AlignBottom)
        self.hero_meta = QLabel("")
        self.hero_meta.setObjectName("cardMeta")
        head.addWidget(self.hero_meta, 0, Qt.AlignBottom)
        head.addStretch(1)
        self.trend_btn = QPushButton("趋势")
        self.trend_btn.setObjectName("toggle")
        self.trend_btn.setCheckable(True)
        self.trend_btn.setCursor(Qt.PointingHandCursor)
        self.trend_btn.setFixedHeight(26)
        self.trend_btn.setToolTip(
            "显示拟合趋势曲线（局部加权线性回归；跨越无数据区间但不外推；需至少 4 个有效数据日）")
        self.trend_btn.clicked.connect(lambda *_: self._refresh())
        head.addWidget(self.trend_btn)
        lay.addLayout(head)

        sub = QLabel("横轴：日期 · 纵轴：100 积分折算金额（元/日）= 当日平台折算金额 ÷ 当日积分 × 100；"
                     "点一下主图后滚轮缩放横轴 · 拖动平移 · 双击复位")
        sub.setObjectName("heroSub")
        lay.addWidget(sub)

        self.legend_host = QWidget()
        self.legend_layout = QHBoxLayout(self.legend_host)
        self.legend_layout.setContentsMargins(0, 2, 0, 2)
        self.legend_layout.setSpacing(14)
        lay.addWidget(self.legend_host)

        self.main_chart = MultiLineChart()
        self.main_chart.setMinimumHeight(200)
        lay.addWidget(self.main_chart, 1)
        return card

    def _mini_card(self, title: str, color: str, style: str, kind: str):
        card = QFrame()
        card.setObjectName("card")
        card.setMinimumHeight(150)
        card.setMaximumHeight(250)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 10, 14, 8)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(6)
        lab = QLabel(title)
        lab.setObjectName("cardTitle")
        head.addWidget(lab)
        val = QLabel("—")
        val.setStyleSheet(
            f"color:{TEXT}; font-family:'{NUM}'; font-size:14px; font-weight:700;")
        head.addWidget(val)
        head.addStretch(1)
        meta = QLabel("")
        meta.setObjectName("cardMeta")
        head.addWidget(meta)
        lay.addLayout(head)
        if kind == "rank":
            widget = RankBars()
        else:
            widget = TimeSeriesChart(color, style)
            widget.setMinimumHeight(88)
        lay.addWidget(widget, 1)
        return card, val, meta, widget

    def _build_bottom(self):
        row = QHBoxLayout()
        row.setSpacing(12)
        c1, self.credit_val, self.credit_meta, self.credit_chart = self._mini_card(
            "每日积分消耗", VIOLET, "bar", "chart")
        c2, self.cost_val, self.cost_meta, self.cost_chart = self._mini_card(
            "每日平台折算金额", ORANGE, "bar", "chart")
        c3, self.rank_val, self.rank_meta, self.rank = self._mini_card(
            "模型对比 · 区间平均 100 积分折算金额", TEXT_2, "bar", "rank")
        for c in (c1, c2, c3):
            row.addWidget(c, 1)
        return row

    # ---------- 数据
    def set_snapshot(self, snap):
        self.snap = snap
        self._sync_chips()
        if not self._init_range:
            self._init_range = True
            self._ensure_default_range(snap)
        self._refresh()

    def _ensure_default_range(self, snap):
        """近 30 天没有可折算数据时退回「全部」，避免首次打开看到空图。"""
        keys = self._keys(snap)
        has = any((snap.daily_total.get(k) or {}).get("cost_wb")
                  and (snap.daily_total.get(k) or {}).get("credit") for k in keys)
        if not has and snap.daily_total:
            self.range_key = "all"
            self.range_seg.set_value("all")

    def _keys(self, snap) -> list[str]:
        today = date.fromisoformat(snap.today)
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return day_span(self.custom_start, self.custom_end)
        if self.range_key == "today":
            return [today.isoformat()]
        if self.range_key == "7d":
            return day_span(today - timedelta(days=6), today)
        if self.range_key == "30d":
            return day_span(today - timedelta(days=29), today)
        days = sorted(snap.daily_total)
        if not days:
            return []
        return day_span(date.fromisoformat(days[0]), today)

    def _bucket(self, snap, key: str, day: str):
        if key:
            return ((getattr(snap, "model_daily_total", None) or {})
                    .get(key) or {}).get(day)
        return snap.daily_total.get(day)

    def _excluded_models(self, items: list[dict]):
        excluded = [it["model"] for it in items
                    if it["model"] not in self._eligible and it["all_requests"] > 0]
        if not excluded:
            return ""
        names = "、".join(short_model(m) for m in excluded[:4])
        if len(excluded) > 4:
            names += f" 等 {len(excluded)} 个"
        return ("对比需同时有平台积分与平台折算金额（且非 Flash 估算）；"
                f"{names} 不满足条件，不参与对比")

    def _update_chip_note(self):
        parts = []
        if self._excluded_note:
            parts.append(self._excluded_note)
        if self.compare_mode:
            parts.append(f"比较模式：点选多个模型叠加对比（最多 {self.MAX_COMPARE} 个），再点一次取消")
        elif self.selected_models:
            parts.append("单选模式：点击其他模型直接切换；点亮「比较」可叠加对比")
        else:
            parts.append("点击模型直接切换查看；点亮「比较」后可多选对比")
        self.chip_note.setText("　".join(parts))

    def _color_map(self) -> dict[str, str]:
        return {m: MODEL_PALETTE[i % len(MODEL_PALETTE)]
                for i, m in enumerate(self._eligible)}

    def _sync_chips(self):
        snap = self.snap
        items = model_overview(snap) if snap is not None else []
        self._overview = {it["model"]: it for it in items}
        # 估算模式（未定价按 Flash 估算）产生的条目不是真实官方价，不参与价格对比
        eligible = [it["model"] for it in items
                    if it["cost_wb"] > 0 and it["credit"] > 0 and it.get("estimated", 0) == 0]
        eligible.sort(key=lambda m: (-self._overview[m]["credit"], m))
        self._eligible = eligible
        self.selected_models = [m for m in self.selected_models if m in eligible][:self.MAX_COMPARE]
        self._excluded_note = self._excluded_models(items)
        self._update_chip_note()
        sig = tuple(eligible)
        if sig == self._chip_sig:
            self._sync_compare_button()
            self._sync_chip_checks()
            return
        self._chip_sig = sig
        while self.chip_flow.count():
            item = self.chip_flow.takeAt(0)
            w = item.widget()
            if w is not None and w is not self.compare_btn:
                w.setParent(None)
                w.deleteLater()
        self._chips = {}
        specs = [("", "全部模型")] + [(m, short_model(m)) for m in eligible]
        for key, label in specs:
            btn = QPushButton(label)
            btn.setObjectName("modelChip")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if key:
                ov = self._overview[key]
                btn.setToolTip(
                    f"{key}\n累计平台折算 ¥{ov['cost_wb']:,.2f} · 积分 {ov['credit']:,.1f} · "
                    f"{ov['all_requests']:,} 次请求")
            else:
                btn.setToolTip("不选单个模型：按全部模型汇总（平台口径）计算")
            btn.clicked.connect(lambda _=False, k=key: self._select_model(k))
            self._chips[key] = btn
            self.chip_flow.addWidget(btn)
        self.chip_flow.addWidget(self.compare_btn)
        self._sync_compare_button()
        self._sync_chip_checks()
        self.chip_host.updateGeometry()

    def _sync_compare_button(self):
        can_compare = len(self._eligible) >= 2
        if not can_compare and self.compare_mode:
            self.compare_mode = False
            if len(self.selected_models) > 1:
                self.selected_models = [self.selected_models[0]]
            self._update_chip_note()
        self.compare_btn.setEnabled(can_compare)
        self.compare_btn.setChecked(self.compare_mode and can_compare)
        self.compare_btn.setToolTip(
            "比较模式：点亮后点击多个模型可叠加对比（最多 6 个）；"
            "未点亮时点击模型直接切换为单个模型（替换而不是追加）"
            if can_compare else "至少需要 2 个可比模型才能开启比较")

    def _sync_chip_checks(self):
        for key, btn in self._chips.items():
            want = (not self.selected_models) if key == "" else (key in self.selected_models)
            btn.setChecked(want)

    def _on_compare_clicked(self):
        want = bool(self.compare_btn.isChecked()) and len(self._eligible) >= 2
        self.compare_mode = want
        if not want and len(self.selected_models) > 1:
            # 退出比较模式时折叠为单选：保留最先选中的模型
            self.selected_models = [self.selected_models[0]]
        self.compare_btn.setChecked(want)
        self._update_chip_note()
        self._sync_chip_checks()
        self._refresh()

    def _select_model(self, key: str):
        """模型筹码点击：默认单选切换；「比较」点亮后为多选叠加（≤ MAX_COMPARE）。"""
        if key == "":
            self.selected_models = []
            self.compare_mode = False
            self.compare_btn.setChecked(False)
        elif self.compare_mode:
            if key in self.selected_models:
                self.selected_models.remove(key)
                if not self.selected_models:
                    self.compare_mode = False
                    self.compare_btn.setChecked(False)
            elif len(self.selected_models) >= self.MAX_COMPARE:
                self.chip_note.setText(f"最多同时对比 {self.MAX_COMPARE} 个模型（请先取消一个已选模型）")
                self._sync_chip_checks()
                return
            else:
                self.selected_models.append(key)
        else:
            self.selected_models = [key]
        self._update_chip_note()
        self._sync_chip_checks()
        self._refresh()

    def _series_defs(self) -> list[dict]:
        if not self.selected_models:
            return [{"key": "", "name": "全部模型", "color": ORANGE}]
        ordered = [m for m in self._eligible if m in self.selected_models]
        cmap = self._color_map()
        return [{"key": m, "name": short_model(m),
                 "color": cmap.get(m, MODEL_PALETTE[0])} for m in ordered]

    def _set_legend(self, defs: list[dict], totals: dict,
                    trend_on: bool = False, trend_shown: bool = False):
        while self.legend_layout.count():
            item = self.legend_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for d in defs:
            v = totals.get(d["key"])
            val = "—" if v is None else f"¥{v:,.2f}"
            lab = QLabel(f"● {d['name']}  {val}")
            lab.setStyleSheet(f"color:{d['color']}; font-size:11px; font-weight:600;")
            lab.setToolTip(f"{d['name']} · 区间平均 100 积分折算金额 {val}（元/日）")
            self.legend_layout.addWidget(lab)
        if trend_on and trend_shown:
            lab = QLabel("┄ 趋势（拟合）")
            lab.setStyleSheet(f"color:{TEXT_2}; font-size:11px; font-weight:500;")
            lab.setToolTip("局部加权线性回归趋势：仅由前后有效数据拟合，不替代真实点值；两端不外推")
            self.legend_layout.addWidget(lab)
        self.legend_layout.addStretch(1)

    def _refresh(self):
        snap = self.snap
        if snap is None:
            return
        self._sync_range_controls()
        keys = self._keys(snap)
        multi_year = len({k[:4] for k in keys}) > 1
        labels = [f"{k[2:4]}/{k[5:7]}/{k[8:10]}" if multi_year else f"{k[5:7]}/{k[8:10]}"
                  for k in keys]
        tips = [f"{k} · 100 积分折算金额（元/日）" for k in keys]
        defs = self._series_defs()

        series = []
        totals: dict[str, float | None] = {}
        for d in defs:
            vals = []
            cw = cr = 0.0
            for day in keys:
                b = self._bucket(snap, d["key"], day)
                if b:
                    cw += float(b.get("cost_wb") or 0.0)
                    cr += float(b.get("credit") or 0.0)
                vals.append(core.credit_value_per_100(b) if b else None)
            series.append({"name": d["name"], "color": d["color"], "values": vals})
            totals[d["key"]] = (cw / cr * 100.0) if (cr > 0 and cw > 0) else None

        # 趋势拟合：每个序列至少 4 个有效数据日才可用；不足时自动关闭并禁用按钮
        valid_counts = [sum(1 for v in s["values"] if v is not None) for s in series]
        can_trend = bool(series) and any(c >= 4 for c in valid_counts)
        if not can_trend and self.trend_btn.isChecked():
            self.trend_btn.setChecked(False)
        self.trend_btn.setEnabled(can_trend)
        self.trend_btn.setToolTip(
            "显示拟合趋势曲线（局部加权线性回归；跨越无数据区间但不外推；需至少 4 个有效数据日）"
            if can_trend else "有效数据日不足 4 天，无法拟合趋势")
        trend_on = bool(self.trend_btn.isChecked()) and can_trend
        trend_series = []
        if trend_on:
            for s in series:
                key = tuple(s["values"])
                tv = self._trend_cache.get(key)
                if tv is None:
                    tv = compute_trend(s["values"])
                    if len(self._trend_cache) >= 32:
                        self._trend_cache.clear()
                    self._trend_cache[key] = tv
                if any(v is not None for v in tv):
                    trend_series.append({"name": s["name"], "color": s["color"], "values": tv})

        # 所选模型的合并日序列：区间平均 / 最高单日 / 最低单日 / 每日积分与金额图
        comb_vals: list[float | None] = []
        credit_pts, cost_pts = [], []
        tot_cw = tot_cr = 0.0
        req_sum = 0
        for day, lab in zip(keys, labels):
            cw = cr = 0.0
            for d in defs:
                b = self._bucket(snap, d["key"], day)
                if not b:
                    continue
                cw += float(b.get("cost_wb") or 0.0)
                cr += float(b.get("credit") or 0.0)
                req_sum += int(b.get("requests") or 0)
            tot_cw += cw
            tot_cr += cr
            comb_vals.append((cw / cr * 100.0) if (cr > 0 and cw > 0) else None)
            credit_pts.append({"label": lab, "tip": day, "value": cr})
            cost_pts.append({"label": lab, "tip": day, "value": cw})
        avg = (tot_cw / tot_cr * 100.0) if (tot_cr > 0 and tot_cw > 0) else None
        valid = [(v, keys[i]) for i, v in enumerate(comb_vals) if v is not None]

        # 整体可能「有金额也有积分」，但没有任何一天同时具备两者（如 A 日只有金额、B 日只有积分），
        # 此时没有可展示的单日折算值，KPI 与主图都按无数据处理，不能取 max/min 空序列。
        if avg is None or not valid:
            avg = None
            self.k_avg.set_value("—", "元/日", "所选区间没有可折算的「平台金额 + 积分」同日数据")
            self.hero_value.setText("—")
            self.k_high.set_value("—", "元/日", "无可折算日期")
            self.k_low.set_value("—", "元/日", "无可折算日期")
        else:
            self.k_avg.set_value(f"¥{avg:,.2f}", "元/日",
                                 "100 积分 = 平台折算金额 ÷ 积分 × 100")
            hi_v, hi_d = max(valid)
            lo_v, lo_d = min(valid)
            self.hero_value.setText(f"¥{avg:,.2f}")
            self.k_high.set_value(f"¥{hi_v:,.2f}", "元/日", f"{hi_d} · 最高单日")
            self.k_low.set_value(f"¥{lo_v:,.2f}", "元/日", f"{lo_d} · 最低单日")
        self.k_sum.set_value(fmt_money(tot_cw), "CNY",
                             f"积分 {tot_cr:,.1f} · 请求 {req_sum:,} 次")

        if keys:
            span = compact_span(date.fromisoformat(keys[0]), date.fromisoformat(keys[-1]))
            if not self.selected_models:
                scope_txt = "全部模型"
            elif len(series) == 1:
                scope_txt = f"单模型 · {series[0]['name']}"
            else:
                scope_txt = f"{len(series)} 个模型对比"
            self.hero_meta.setText(f"· {span}（{len(keys)} 天）· {scope_txt}")
        else:
            self.hero_meta.setText("· 暂无数据区间")

        self._set_legend(defs, totals, trend_on=trend_on, trend_shown=bool(trend_series))
        empty = ("当前时间范围暂无数据" if not keys else
                 "所选模型在该区间没有平台积分与折算金额数据")
        self.main_chart.set_data(labels, tips, series, empty=empty, unit="¥",
                                 trend=trend_series)

        self.credit_chart.set_data(credit_pts, tip_fmt=lambda v: f"{v:,.1f} 积分",
                                   empty="所选区间暂无平台积分记录")
        self.cost_chart.set_data(cost_pts, tip_fmt=lambda v: f"¥{v:,.2f}",
                                 empty="所选区间暂无平台折算金额")
        self.credit_val.setText(f"{tot_cr:,.1f}")
        self.cost_val.setText(fmt_money(tot_cw))
        self.credit_meta.setText("积分/日")
        self.cost_meta.setText("元/日")

        rows = []
        cmap = self._color_map()
        for idx, m in enumerate(self._eligible):
            agg = sum_model_buckets(
                (getattr(snap, "model_daily_total", None) or {}).get(m, {}), keys)
            v = ((agg["cost_wb"] / agg["credit"] * 100.0)
                 if (agg["credit"] > 0 and agg["cost_wb"] > 0) else None)
            if v is None:
                continue
            if self.selected_models:
                selected = m in self.selected_models
                color = cmap.get(m, DIM_BAR) if selected else DIM_BAR
            else:
                selected = True
                color = cmap.get(m, MODEL_PALETTE[idx % len(MODEL_PALETTE)])
            rows.append({"name": short_model(m), "value": v,
                         "text": f"¥{v:.2f}", "color": color, "selected": selected})
        rows.sort(key=lambda r: -r["value"])
        self.rank.set_rows(rows, empty="所选区间暂无可对比模型")
        self.rank_val.setText("")
        self.rank_meta.setText(f"{len(rows)} 个模型 · 区间加权")

    # ---------- 使用报告（仅手动生成，生成后冻结为快照）
    def generate_usage_report(self):
        """按当前总览日期范围立即计算并打开使用报告子窗口。"""
        snap = self.snap
        if snap is None:
            return
        rep = build_usage_report(snap, self._keys(snap))
        if not rep["totals"]["active_days"]:
            self.live_note.setText("所选区间暂无用量记录，无法生成使用报告")
            self._note_timer.start(3500)
            return
        old = self._report_window
        if old is not None:
            self._report_window = None
            try:
                old.close()
            except RuntimeError:
                pass
        win = UsageReportWindow(self, rep)
        win.closed.connect(lambda w=win: self._forget_report_window(w))
        self._report_window = win
        scr = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        avail = scr.availableGeometry()
        win.move(avail.left() + max(8, (avail.width() - win.width()) // 2),
                 avail.top() + max(8, (avail.height() - win.height()) // 2))
        win.show()
        win.raise_()
        win.activateWindow()

    def _restore_live_note(self):
        try:
            self.live_note.setText("随主看板实时刷新 · 只读本地数据")
        except RuntimeError:
            pass

    def _forget_report_window(self, win):
        if self._report_window is win:
            self._report_window = None
        win.deleteLater()

    # ---------- 区间
    def _on_range(self, key: str):
        self.range_key = key
        self.range_seg.set_value(key)
        self._sync_range_controls()
        if self.snap:
            self._refresh()

    def _effective_range(self) -> tuple[date, date]:
        today = date.fromisoformat(self.snap.today) if self.snap else datetime.now(core.CN_TZ).date()
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            return self.custom_start, self.custom_end
        if self.range_key not in {k for k, _ in RANGES}:
            return today, today
        days = sorted(self.snap.daily_total) if self.snap else []
        earliest = date.fromisoformat(days[0]) if days else None
        return preset_bounds(today, self.range_key, earliest)

    def _sync_range_controls(self):
        today = date.fromisoformat(self.snap.today) if self.snap else datetime.now(core.CN_TZ).date()
        if self.range_key == "custom" and self.custom_start and self.custom_end:
            s, e = self.custom_start, self.custom_end
            self.range_btn.set_state(f"{s:%Y-%m-%d} → {e:%Y-%m-%d}", True)
        else:
            s, e = self._effective_range() if self.snap else (today, today)
            self.range_btn.set_state("日期范围", False)
        days = (e - s).days + 1
        self.range_meta.setText(f"{compact_span(s, e)} · {days} 天 · 按日")
        self.range_btn.setToolTip(
            f"当前区间：{s:%Y-%m-%d} 至 {e:%Y-%m-%d}（{days} 天）\n"
            "点击打开日历选择日期范围（含首尾，北京时间自然日）")

    def open_range_popup(self):
        if not self.snap:
            return
        old = self._range_popup
        if old is not None:
            try:
                old.close()
            except RuntimeError:
                self._range_popup = None
        start, end = self._effective_range()
        popup = DateRangePopup(self, today=date.fromisoformat(self.snap.today),
                               start=start, end=end, min_date=MIN_RANGE_DATE)
        popup.applied.connect(self.apply_custom_range)
        popup.closed.connect(lambda p=popup: self._forget_range_popup(p))
        popup.adjustSize()
        btn = self.range_btn
        anchor = btn.mapToGlobal(QPoint(0, btn.height() + 6))
        scr = QApplication.screenAt(anchor) or QApplication.primaryScreen()
        avail = scr.availableGeometry()
        pw, ph = popup.width(), popup.height()
        x = min(max(anchor.x(), avail.left() + 8), max(avail.left() + 8, avail.right() - pw - 8))
        y = anchor.y()
        if y + ph > avail.bottom() - 8:
            y = btn.mapToGlobal(QPoint(0, 0)).y() - ph - 6
        y = max(avail.top() + 8, y)
        popup.move(x, y)
        self._range_popup = popup
        popup.show()
        popup.activateWindow()
        popup.setFocus()

    def _forget_range_popup(self, popup):
        if self._range_popup is popup:
            self._range_popup = None
        popup.deleteLater()

    def apply_custom_range(self, start: date, end: date):
        today = date.fromisoformat(self.snap.today) if self.snap \
            else datetime.now(core.CN_TZ).date()
        start, end = clamp_range(start, end, today)
        self.custom_start, self.custom_end = start, end
        self.range_key = "custom"
        self.range_seg.clear()
        self._sync_range_controls()
        if self.snap:
            self._refresh()

    def _notify_closed(self):
        if not self._closed_sent:
            self._closed_sent = True
            self.closed.emit()

    def _close_children(self):
        try:
            if self._report_window is not None:
                rw = self._report_window
                self._report_window = None
                rw.close()
        except RuntimeError:
            self._report_window = None
        try:
            if self._range_popup is not None:
                self._range_popup.close()
                self._range_popup = None
        except RuntimeError:
            self._range_popup = None

    def reject(self):
        """Esc / 取消：清理弹层与报告窗口并通知父窗口，再走 QDialog.reject 隐藏。"""
        self._close_children()
        self._notify_closed()
        super().reject()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()

    def closeEvent(self, event):
        self._close_children()
        self._notify_closed()
        super().closeEvent(event)


def _pct(part: float, total: float) -> float:
    return (100.0 * float(part) / float(total)) if total else 0.0


def build_usage_report(snap, keys) -> dict:
    """按给定日期集合从快照计算使用报告统计（纯函数，返回结果不与后续快照变化联动）。

    口径：
      - 每日请求/Token 取 day_bounds（全部记录，含未定价与本地部署），缺失时退回 daily_total；
      - 积分取 daily_total.credit（全部记录的平台实际扣减）；费用取平台折算 cost_wb / 自付 cost_api；
      - 单日使用跨度 = 当日最早与最晚用量记录时间差（小时）；单日最低积分只统计有积分记录的活跃日。
    """
    key_list = [str(k) for k in (keys or [])]
    bounds = getattr(snap, "day_bounds", None) or {}
    daily_all = getattr(snap, "daily_total", None) or {}
    hourly_all = getattr(snap, "hourly_total_by_day", None) or {}
    days: list[dict] = []
    for day in key_list:
        b = bounds.get(day) or {}
        d = daily_all.get(day) or {}
        req = int(b.get("requests", d.get("requests", 0)) or 0)
        tok = int(b.get("tokens", d.get("total", 0)) or 0)
        cred = float(d.get("credit") or 0.0)
        cwb = float(d.get("cost_wb") or 0.0)
        capi = float(d.get("cost_api") or 0.0)
        local = int(d.get("tokens_local") or 0)
        hrs = sorted(int(h) for h in (hourly_all.get(day) or {}))
        if not (req > 0 or tok > 0 or cred > 0 or hrs):
            continue
        fts, lts = b.get("first_ts"), b.get("last_ts")
        span_h = None
        if isinstance(fts, int) and isinstance(lts, int) and lts >= fts:
            span_h = (lts - fts) / 3_600_000.0
        days.append({"day": day, "requests": req, "tokens": tok, "credit": cred,
                     "cost_wb": cwb, "cost_api": capi, "tokens_local": local,
                     "hours": hrs, "first_ts": fts, "last_ts": lts,
                     "span_hours": span_h})

    totals = {
        "days": len(key_list), "active_days": len(days),
        "requests": sum(d["requests"] for d in days),
        "tokens": sum(d["tokens"] for d in days),
        "credit": sum(d["credit"] for d in days),
        "cost_wb": sum(d["cost_wb"] for d in days),
        "cost_api": sum(d["cost_api"] for d in days),
        "tokens_local": sum(d["tokens_local"] for d in days),
    }
    n_act = totals["active_days"]
    totals["avg_cost_wb"] = (totals["cost_wb"] / n_act) if n_act else None
    totals["avg_credit"] = (totals["credit"] / n_act) if n_act else None
    totals["avg_tokens"] = (totals["tokens"] / n_act) if n_act else None
    totals["avg_requests"] = (totals["requests"] / n_act) if n_act else None

    models: list[dict] = []
    for m, dm in (getattr(snap, "model_daily_total", None) or {}).items():
        agg = sum_model_buckets(dm, [k for k in key_list if k in dm])
        if agg["all_requests"] <= 0 and agg["all_tokens"] <= 0:
            continue
        models.append({"model": m, "requests": agg["all_requests"],
                       "tokens": agg["all_tokens"], "credit": agg["credit"],
                       "cost_wb": agg["cost_wb"], "cost_api": agg["cost_api"],
                       "priced_requests": agg["requests"],
                       "estimated": agg["estimated"]})
    models.sort(key=lambda x: (-x["requests"], -x["tokens"], x["model"]))

    def _leader(field: str):
        cand = [m for m in models if m[field] > 0]
        return max(cand, key=lambda x: (x[field], x["requests"]))["model"] if cand else None

    leaders = {"requests": _leader("requests"), "tokens": _leader("tokens"),
               "credit": _leader("credit"), "cost_wb": _leader("cost_wb")}

    def _pick(metric: str, want_max: bool = True, positive: bool = True):
        src = list(days)
        if positive:
            src = [d for d in src if (d[metric] or 0) > 0]
        if not src:
            return None
        best = (max if want_max else min)(src, key=lambda d: (d[metric], d["day"]))
        return {"day": best["day"], "value": best[metric],
                "requests": best["requests"], "tokens": best["tokens"],
                "credit": best["credit"]}

    peak_credit = _pick("credit", True)
    low_credit = _pick("credit", False)
    peak_tokens = _pick("tokens", True)
    peak_cost = _pick("cost_wb", True)
    estimated_requests = sum(int(m.get("estimated") or 0) for m in models)

    span_pool = [d for d in days if d["span_hours"] is not None]
    longest_span = None
    if span_pool:
        best = max(span_pool, key=lambda d: (d["span_hours"], d["requests"]))
        longest_span = {"day": best["day"], "hours": best["span_hours"],
                        "requests": best["requests"]}
    hour_pool = [d for d in days if d["hours"]]
    max_active_hours = None
    if hour_pool:
        best = max(hour_pool, key=lambda d: (len(d["hours"]), d["credit"]))
        max_active_hours = {"day": best["day"], "hours": len(best["hours"])}

    earliest = latest = None
    for d in days:
        for ts, is_first in ((d["first_ts"], True), (d["last_ts"], False)):
            if not isinstance(ts, int):
                continue
            dt = datetime.fromtimestamp(ts / 1000, core.CN_TZ)
            mins = dt.hour * 60 + dt.minute
            if is_first and (earliest is None or mins < earliest["_m"]):
                earliest = {"day": d["day"], "time": dt.strftime("%H:%M"), "_m": mins}
            if (not is_first) and (latest is None or mins >= latest["_m"]):
                latest = {"day": d["day"], "time": dt.strftime("%H:%M"), "_m": mins}
    if earliest is not None:
        earliest = {"day": earliest["day"], "time": earliest["time"]}
    if latest is not None:
        latest = {"day": latest["day"], "time": latest["time"]}

    streak = {"start": None, "end": None, "days": 0}
    prev = None
    run_start = None
    run_len = 0
    for ds in sorted(d["day"] for d in days):
        cur = date.fromisoformat(ds)
        if prev is not None and (cur - prev).days == 1:
            run_len += 1
        else:
            run_start = cur
            run_len = 1
        if run_len > streak["days"]:
            streak = {"start": run_start.isoformat(), "end": ds, "days": run_len}
        prev = cur

    h_req = [0] * 24
    h_cred = [0.0] * 24
    h_cost = [0.0] * 24
    model_hourly = getattr(snap, "model_hourly_by_day", None) or {}
    if model_hourly:
        # 单模型小时桶记录全部记录（含未定价/本地部署），与 total 口径一致
        for dm in model_hourly.values():
            for day in key_list:
                for h, b in (dm.get(day) or {}).items():
                    try:
                        hi = int(h)
                    except (TypeError, ValueError):
                        continue
                    if 0 <= hi < 24:
                        h_req[hi] += int(b.get("all_requests") or 0)
                        h_cred[hi] += float(b.get("credit") or 0.0)
                        h_cost[hi] += float(b.get("cost_wb") or 0.0)
    else:
        for day in key_list:
            for h, b in (hourly_all.get(day) or {}).items():
                try:
                    hi = int(h)
                except (TypeError, ValueError):
                    continue
                if 0 <= hi < 24:
                    h_req[hi] += int(b.get("requests") or 0)
                    h_cred[hi] += float(b.get("credit") or 0.0)
                    h_cost[hi] += float(b.get("cost_wb") or 0.0)

    def _argmax(arr):
        best = -1
        for i, v in enumerate(arr):
            if v > 0 and (best < 0 or v > arr[best]):
                best = i
        return best

    # 积分峰值只在有积分记录时给出；全零积分不冒充「按积分」峰值（请求峰值单独给）
    has_credit_hours = any(v > 0 for v in h_cred)
    peak_hour_credit = _argmax(h_cred) if has_credit_hours else None
    peak_hour_requests = _argmax(h_req)

    def _top(metric: str, n: int = 3):
        src = sorted([d for d in days if (d[metric] or 0) > 0],
                     key=lambda d: (-d[metric], d["day"]))[:n]
        return [{"day": d["day"], "value": d[metric], "requests": d["requests"],
                 "tokens": d["tokens"], "credit": d["credit"]} for d in src]

    return {
        "keys": key_list,
        "start": key_list[0] if key_list else "",
        "end": key_list[-1] if key_list else "",
        "generated_at": time.time(),
        "has_bounds": bool(bounds),
        "totals": totals,
        "days": days,
        "models": models,
        "leaders": leaders,
        "peak_credit": peak_credit, "low_credit": low_credit,
        "peak_tokens": peak_tokens, "peak_cost": peak_cost,
        "estimated_requests": estimated_requests,
        "longest_span": longest_span, "max_active_hours": max_active_hours,
        "earliest": earliest, "latest": latest, "streak": streak,
        "hourly": {"requests": h_req, "credits": h_cred, "cost_wb": h_cost,
                   "has_credit": has_credit_hours,
                   "peak_hour_credit": peak_hour_credit,
                   "peak_hour_requests": peak_hour_requests},
        "top_credit_days": _top("credit"), "top_token_days": _top("tokens"),
    }


def report_headline(rep: dict) -> str:
    """报告头部的结论句（按统计快照生成，避免模板堆砌）。"""
    tot = rep.get("totals") or {}
    if not tot.get("active_days"):
        return "所选区间没有用量记录。"
    models = rep.get("models") or []
    leaders = rep.get("leaders") or {}
    parts = [f"区间内活跃 {tot['active_days']} 天，共发起 {tot['requests']:,} 次请求、"
             f"消耗 {fmt_tokens(tot['tokens'])} tokens"]
    top = leaders.get("requests")
    if top:
        row = next((m for m in models if m["model"] == top), None)
        share = _pct(row["requests"], tot["requests"]) if row else 0.0
        parts.append(f"最常用模型是 {short_model(top)}（占请求 {share:.1f}%）")
    pk = rep.get("peak_credit")
    if pk:
        parts.append(f"最投入的一天是 {pk['day']}（单日 {pk['value']:,.1f} 积分）")
    sp = rep.get("longest_span")
    if sp and sp.get("hours") is not None and sp["hours"] >= 0.05:
        parts.append(f"当日最长使用跨度 {sp['hours']:.1f} 小时")
    return "；".join(parts) + "。"


class AwardCard(QFrame):
    """使用报告奖项卡：色点 + 小标题 + 大数值 + 说明。"""

    def __init__(self, title: str, accent: str, parent=None):
        super().__init__(parent)
        self.setObjectName("awardCard")
        self.setMinimumHeight(82)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 9, 14, 8)
        lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(7)
        dot = QWidget()
        dot.setFixedSize(6, 6)
        dot.setStyleSheet(f"background:{accent}; border-radius:3px;")
        top.addWidget(dot)
        lab = QLabel(title)
        lab.setObjectName("awardLabel")
        top.addWidget(lab)
        top.addStretch(1)
        lay.addLayout(top)
        self.value = QLabel("—")
        self.value.setObjectName("awardValue")
        lay.addWidget(self.value)
        self.sub = ElidedLabel("", MUTED, 11, QFont.Normal)
        lay.addWidget(self.sub)
        lay.addStretch(1)

    def set_value(self, value: str, sub: str = ""):
        self.value.setText(value)
        self.sub.setText(sub)
        self.sub.setToolTip(sub)


class UsageReportWindow(QDialog):
    """使用报告子窗口：展示点击「生成使用报告」时刻冻结的区间统计快照（不随看板刷新）。"""

    closed = Signal()

    def __init__(self, parent, report: dict):
        super().__init__(parent, Qt.Window | Qt.FramelessWindowHint)
        self.report = report
        self._drag = None
        self._closed_sent = False
        self.setObjectName("root")
        self.setWindowTitle("使用报告")
        scr = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1160, scr.width() - 60), min(900, scr.height() - 50))
        self.setMinimumSize(1010, 790)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("root")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(20, 12, 20, 10)
        lay.setSpacing(10)

        lay.addWidget(self._build_banner())
        lay.addLayout(self._build_kpis())
        lay.addLayout(self._build_awards())
        lay.addLayout(self._build_bottom(), 1)

        foot = QLabel("本报告按点击「生成使用报告」时的数据快照生成，不随看板实时刷新；"
                      "用量含全部模型（未定价/本地部署只统计用量），费用只含平台折算 cost_wb；"
                      "单日使用跨度 = 当日最早与最晚用量记录时间差，最低积分只统计有积分记录的活跃日。")
        foot.setObjectName("hint")
        foot.setWordWrap(True)
        lay.addWidget(foot)
        outer.addWidget(body, 1)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet("background: transparent;")
        self._grip = grip

    # ---------- 头
    def _build_header(self):
        bar = QFrame()
        bar.setObjectName("titlebar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 12, 0)
        lay.setSpacing(10)
        title = QLabel("使用报告 · 区间使用洞察")
        title.setObjectName("appname")
        lay.addWidget(title)
        rep = self.report
        range_txt = (f"{rep.get('start', '')} → {rep.get('end', '')} · "
                     f"{(rep.get('totals') or {}).get('days', 0)} 天")
        sub = QLabel(range_txt)
        sub.setObjectName("hint")
        lay.addWidget(sub, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        stamp = datetime.fromtimestamp(float(rep.get("generated_at") or time.time()),
                                       core.CN_TZ).strftime("%m-%d %H:%M:%S")
        snap_lab = QLabel(f"手动生成于 {stamp} · 快照冻结")
        snap_lab.setObjectName("hint")
        lay.addWidget(snap_lab)
        close = QPushButton("✕")
        close.setObjectName("winbtn")
        close.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(lambda *_: self.close())
        lay.addWidget(close)
        bar.mousePressEvent = self._press
        bar.mouseMoveEvent = self._move
        bar.mouseReleaseEvent = self._release
        return bar

    def _press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _move(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def _release(self, e):
        self._drag = None

    # ---------- 区块
    def _build_banner(self):
        rep = self.report
        card = QFrame()
        card.setObjectName("heroCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 11, 18, 11)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(10)
        title = QLabel("使用报告")
        title.setObjectName("heroTitle")
        head.addWidget(title)
        tot = rep.get("totals") or {}
        head.addWidget(self._hint(f"{tot.get('active_days', 0)} 个活跃日 / 共 {tot.get('days', 0)} 天"), 0, Qt.AlignBottom)
        est = int(rep.get("estimated_requests") or 0)
        self.estimate_note = QLabel(f"含估算 {est:,} 次（未定价按 Flash 估算）")
        self.estimate_note.setObjectName("chipWarn")
        self.estimate_note.setFixedHeight(20)
        self.estimate_note.setToolTip("当前看板启用了「未定价模型按 Flash 估算」，报告金额含估算部分，非全部真实官方价")
        self.estimate_note.setVisible(est > 0)
        head.addWidget(self.estimate_note, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self._hint("按当前总览日期范围手动统计"), 0, Qt.AlignBottom)
        lay.addLayout(head)
        line = QLabel(report_headline(rep))
        line.setWordWrap(True)
        line.setStyleSheet(f"color:{TEXT}; font-size:13px; font-weight:600;")
        lay.addWidget(line)
        return card

    @staticmethod
    def _hint(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("hint")
        return lab

    def _build_kpis(self):
        rep = self.report
        tot = rep.get("totals") or {}
        row = QHBoxLayout()
        row.setSpacing(10)
        cards = [
            KpiCard("活跃天数", GREEN, compact=True),
            KpiCard("总请求", BLUE, compact=True),
            KpiCard("总 Tokens", SKY, compact=True),
            KpiCard("总积分", VIOLET, compact=True),
            KpiCard("平台折算金额", ORANGE, compact=True),
            KpiCard("最长连续使用", ORANGE_2, compact=True),
        ]
        avg_req = tot.get("avg_requests") or 0.0
        avg_tok = tot.get("avg_tokens") or 0.0
        avg_cr = tot.get("avg_credit") or 0.0
        avg_cost = tot.get("avg_cost_wb") or 0.0
        cards[0].set_value(f"{tot.get('active_days', 0):,}", "天",
                           f"区间 {tot.get('days', 0)} 天自然日")
        cards[1].set_value(f"{tot.get('requests', 0):,}", "次",
                           f"日均 {avg_req:.1f} 次（活跃日）")
        cards[2].set_value(fmt_tokens(tot.get("tokens", 0)), "",
                           f"日均 {fmt_tokens(avg_tok)} · 本地 {fmt_tokens(tot.get('tokens_local', 0))}")
        cards[3].set_value(f"{tot.get('credit', 0):,.1f}", "积分",
                           f"日均 {avg_cr:,.1f} 积分（活跃日）")
        cards[4].set_value(fmt_money(tot.get("cost_wb", 0.0)), "CNY",
                           f"日均 {fmt_money(avg_cost)} · 自付 {fmt_money(tot.get('cost_api', 0.0))}")
        streak = rep.get("streak") or {}
        cards[5].set_value(f"{streak.get('days', 0)}", "天",
                           f"{streak.get('start') or '—'} → {streak.get('end') or '—'}")
        for c in cards:
            row.addWidget(c, 1)
        self.kpi_cards = cards
        return row

    def _build_awards(self):
        rep = self.report
        models = rep.get("models") or []
        tot = rep.get("totals") or {}
        grid = QGridLayout()
        grid.setSpacing(10)

        def model_name(m):
            return short_model(m) if m else "—"

        def share_of(model, field):
            if not model:
                return "—"
            row = next((x for x in models if x["model"] == model), None)
            if not row or not tot.get(field):
                return "—"
            return f"{_pct(row[field], tot[field]):.1f}%"

        specs = []
        top = (rep.get("leaders") or {}).get("requests")
        top_row = next((x for x in models if x["model"] == top), None)
        specs.append(("最常用模型", BLUE, model_name(top),
                      f"{top_row['requests']:,} 次 · 占请求 {share_of(top, 'requests')}"
                      if top_row else "暂无请求记录"))
        pk = rep.get("peak_credit")
        specs.append(("单日最高积分", VIOLET,
                      f"{pk['value']:,.1f}" if pk else "—",
                      f"{pk['day']} · {pk['requests']:,} 次请求" if pk else "暂无积分记录"))
        lc = rep.get("low_credit")
        specs.append(("单日最低积分（有积分日）", VIOLET,
                      f"{lc['value']:,.1f}" if lc else "—",
                      f"{lc['day']} · {lc['requests']:,} 次请求" if lc else "暂无积分记录"))
        pt = rep.get("peak_tokens")
        specs.append(("单日最多 Tokens", SKY,
                      fmt_tokens(pt["value"]) if pt else "—",
                      f"{pt['day']} · {pt['requests']:,} 次请求" if pt else "暂无用量记录"))
        pc = rep.get("peak_cost")
        specs.append(("单日最贵（平台折算）", ORANGE,
                      fmt_money(pc["value"]) if pc else "—",
                      f"{pc['day']} · 积分 {pc['credit']:,.1f}" if pc else "暂无平台折算金额"))
        sp = rep.get("longest_span")
        specs.append(("单日最长使用跨度", GREEN,
                      f"{sp['hours']:.1f} 小时" if sp else "—",
                      f"{sp['day']} · 当日 {sp['requests']:,} 次请求" if sp else "暂无时间记录"))
        hourly = rep.get("hourly") or {}
        has_credit = bool(hourly.get("has_credit"))
        ph = hourly.get("peak_hour_credit")
        if has_credit and isinstance(ph, int) and 0 <= ph < 24:
            h_spec = (f"{ph:02d}:00–{(ph + 1) % 24:02d}:00",
                      f"积分 {hourly['credits'][ph]:,.1f} · 请求 {hourly['requests'][ph]:,} 次")
            h_title = "最活跃时段（按积分）"
        else:
            pq = hourly.get("peak_hour_requests")
            if isinstance(pq, int) and 0 <= pq < 24:
                h_spec = (f"{pq:02d}:00–{(pq + 1) % 24:02d}:00",
                          f"无积分记录 · 按请求 {hourly['requests'][pq]:,} 次")
                h_title = "最活跃时段（按请求）"
            else:
                h_spec = ("—", "暂无时段数据")
                h_title = "最活跃时段"
        specs.append((h_title, ORANGE_2, h_spec[0], h_spec[1]))
        streak = rep.get("streak") or {}
        specs.append(("最长连续使用", GREEN,
                      f"{streak.get('days', 0)} 天",
                      f"{streak.get('start') or '—'} → {streak.get('end') or '—'}"))

        self.awards: dict[str, AwardCard] = {}
        for i, (title, accent, value, sub) in enumerate(specs):
            card = AwardCard(title, accent)
            card.set_value(value, sub)
            self.awards[title] = card
            grid.addWidget(card, i // 4, i % 4)
        for col in range(4):
            grid.setColumnStretch(col, 1)
        return grid

    def _build_bottom(self):
        rep = self.report
        models = rep.get("models") or []
        tot = rep.get("totals") or {}
        row = QHBoxLayout()
        row.setSpacing(12)

        # 左：模型偏好
        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 10, 16, 9)
        cl.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("模型偏好 · 请求份额")
        title.setObjectName("cardTitle")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self._hint(f"区间内共 {len(models)} 个模型有使用记录"))
        cl.addLayout(head)
        bars = RankBars()
        bars.setMinimumHeight(118)
        rows = []
        for i, m in enumerate(models):
            rows.append({
                "name": short_model(m["model"]),
                "value": m["requests"],
                "text": f"{_pct(m['requests'], tot.get('requests', 0)):.1f}% · {m['requests']:,}",
                "color": MODEL_PALETTE[i % len(MODEL_PALETTE)],
                "selected": True,
            })
        bars.set_rows(rows, empty="所选区间暂无模型用量")
        bars.setFixedHeight(max(90, min(len(rows), 6) * 26 + 22) if rows else 90)
        cl.addWidget(bars)
        top_days = rep.get("top_credit_days") or []
        if top_days:
            lines = ["单日积分 Top 3（按积分排序）"]
            for i, d in enumerate(top_days, 1):
                lines.append(f"{i}.  {d['day']}  ·  {d['value']:,.1f} 积分  ·  "
                             f"{d['requests']:,} 次  ·  {fmt_tokens(d['tokens'])} tokens")
            top_text = "\n".join(lines)
        else:
            top_text = "单日积分 Top 3（按积分排序）\n暂无积分记录"
        self.top_days_label = QLabel(top_text)
        self.top_days_label.setStyleSheet(f"color:{TEXT_2}; font-size:11px;")
        cl.addWidget(self.top_days_label)
        cl.addStretch(1)
        leaders = rep.get("leaders") or {}
        foot = self._hint(
            "请求最多：{a} · Tokens 最多：{b} · 积分最多：{c} · 花费最多：{d}".format(
                a=short_model(leaders["requests"]) if leaders.get("requests") else "—",
                b=short_model(leaders["tokens"]) if leaders.get("tokens") else "—",
                c=short_model(leaders["credit"]) if leaders.get("credit") else "—",
                d=short_model(leaders["cost_wb"]) if leaders.get("cost_wb") else "—"))
        cl.addWidget(foot)
        self.model_bars = bars
        self.model_foot = foot
        row.addWidget(card, 1)

        # 右：时段分布
        card2 = QFrame()
        card2.setObjectName("card")
        cl2 = QVBoxLayout(card2)
        cl2.setContentsMargins(16, 10, 16, 9)
        cl2.setSpacing(4)
        head2 = QHBoxLayout()
        head2.setSpacing(8)
        hourly = rep.get("hourly") or {}
        has_credit = bool(hourly.get("has_credit"))
        h_req = hourly.get("requests") or [0] * 24
        h_cred = hourly.get("credits") or [0.0] * 24
        ph = hourly.get("peak_hour_credit")
        pq = hourly.get("peak_hour_requests")
        if has_credit and isinstance(ph, int) and 0 <= ph < 24:
            title2 = QLabel("时段分布 · 按积分（0–23 时）")
            meta_text = f"峰值 {ph:02d}:00 · 积分 {h_cred[ph]:,.1f}"
            values = h_cred
            tip_unit = lambda v: f"{v:,.1f} 积分"
        elif isinstance(pq, int) and 0 <= pq < 24:
            title2 = QLabel("时段分布 · 按请求（0–23 时）")
            meta_text = f"峰值 {pq:02d}:00 · 请求 {h_req[pq]:,} 次（无积分记录）"
            values = h_req
            tip_unit = lambda v: f"{v:,.0f} 次"
        else:
            title2 = QLabel("时段分布（0–23 时）")
            meta_text = "暂无时段数据"
            values = h_req
            tip_unit = lambda v: f"{v:,.0f} 次"
        title2.setObjectName("cardTitle")
        head2.addWidget(title2)
        head2.addStretch(1)
        head2.addWidget(self._hint(meta_text))
        cl2.addLayout(head2)
        chart = TimeSeriesChart(VIOLET, "bar")
        chart.setMinimumHeight(108)
        pts = [{"label": f"{h:02d}", "tip": f"{h:02d}:00–{(h + 1) % 24:02d}:00 · 请求 {h_req[h]:,} 次",
                "value": int(values[h]) if values is h_req else values[h]} for h in range(24)]
        chart.set_data(pts, tip_fmt=tip_unit, empty="所选区间暂无时段数据")
        cl2.addWidget(chart, 1)
        er = rep.get("earliest") or {}
        lt = rep.get("latest") or {}
        foot2 = self._hint(
            f"最早请求 {er.get('time', '—')}（{er.get('day', '—')}） · "
            f"最晚请求 {lt.get('time', '—')}（{lt.get('day', '—')}） · "
            f"单日最多活跃 {((rep.get('max_active_hours') or {}).get('hours', 0))} 个小时")
        cl2.addWidget(foot2)
        self.hour_chart = chart
        self.hour_foot = foot2
        row.addWidget(card2, 1)
        return row

    def _notify_closed(self):
        if not self._closed_sent:
            self._closed_sent = True
            self.closed.emit()

    def reject(self):
        """Esc 或关闭：先通知父窗口释放引用，再走 QDialog.reject 隐藏。"""
        self._notify_closed()
        super().reject()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()

    def closeEvent(self, event):
        self._notify_closed()
        super().closeEvent(event)


# ---------------------------------------------------------------- 入口
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--root", default=str(Path.home() / ".workbuddy"))
    ap.add_argument("--title", default="")
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--topmost", action="store_true")
    ap.add_argument("--detail", default="", help="启动后打开标题含该关键词的任务图表")
    ap.add_argument("--range", default="today", choices=[k for k, _ in RANGES])
    ap.add_argument("--since", default="", help="自定义起始日期 YYYY-MM-DD（需与 --until 同时提供）")
    ap.add_argument("--until", default="", help="自定义结束日期 YYYY-MM-DD（含当天）")
    ap.add_argument("--metric", default="cost", choices=[k for k, _ in METRICS])
    ap.add_argument("--shot", default="", help="调试：延时截图主窗口后退出")
    ap.add_argument("--shot-detail", default="", help="调试：截图详情窗口后退出")
    ap.add_argument("--shot-price", default="", help="调试：截图价格变化窗口后退出")
    ap.add_argument("--shot-report", default="", help="调试：按默认区间生成使用报告并截图后退出")
    return ap


def main() -> int:
    opts, _ = build_parser().parse_known_args()

    if bool(opts.since) != bool(opts.until):
        print("--since 与 --until 需同时提供")
        return 2
    if opts.since and opts.until:
        try:
            s, e = date.fromisoformat(opts.since), date.fromisoformat(opts.until)
        except ValueError:
            print("--since / --until 需为 YYYY-MM-DD 格式")
            return 2
        if s > e:
            print("--since 不能晚于 --until")
            return 2
        if s < MIN_RANGE_DATE:
            print(f"--since 不能早于 {MIN_RANGE_DATE.isoformat()}")
            return 2

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(qss())
    app.setFont(font(FONT, 12))
    try:
        app.setWindowIcon(QIcon(str(resource("assets/app_icon.ico"))))
    except Exception:
        pass

    win = MainWindow(opts)
    if opts.topmost:
        win.setWindowFlag(Qt.WindowStaysOnTopHint, True)
    scr = app.primaryScreen().availableGeometry()
    w = min(1280, int(scr.width() * 0.94))
    h = min(920, int(scr.height() * 0.94))
    win.resize(w, h)
    win.move(scr.x() + (scr.width() - w) // 2, scr.y() + max(0, (scr.height() - h) // 3))
    win.metric_seg.set_value(opts.metric)
    win.on_metric_changed(opts.metric)
    win.show()

    if opts.detail:
        QTimer.singleShot(2200, lambda: win.open_detail_by_title(opts.detail))
    if opts.shot:
        def shot():
            win.grab().save(opts.shot)
            if not opts.shot_detail:
                app.quit()
        QTimer.singleShot(3200, shot)
    if opts.shot_detail:
        def shot_detail():
            dlg = next(iter(win.details.values()), None)
            if dlg is not None:
                dlg.grab().save(opts.shot_detail)
            app.quit()
        QTimer.singleShot(4200, shot_detail)
    if opts.shot_price:
        def open_price():
            win.open_price_window()

            def grab_price():
                pw = win._price_window
                if pw is not None:
                    pw.grab().save(opts.shot_price)
                app.quit()
            QTimer.singleShot(600, grab_price)
        QTimer.singleShot(3600, open_price)
    if opts.shot_report:
        def open_report():
            win.open_price_window()
            pw = win._price_window
            if pw is not None:
                pw.generate_usage_report()

            def grab_report():
                pw2 = win._price_window
                rw = getattr(pw2, "_report_window", None) if pw2 is not None else None
                if rw is not None:
                    rw.grab().save(opts.shot_report)
                app.quit()
            QTimer.singleShot(700, grab_report)
        QTimer.singleShot(3600, open_report)
    return app.exec()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        log = Path(tempfile.gettempdir()) / "WorkBuddyTokenCost_gui_error.log"
        try:
            with log.open("w", encoding="utf-8") as f:
                traceback.print_exc(file=f)
        except Exception:
            pass
        sys.exit(1)
