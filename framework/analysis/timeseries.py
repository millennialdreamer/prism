#!/usr/bin/env python3
"""
timeseries.py — 时序分析 lens (第四维「时间」的分析工具)

第四维 = 时间。前三维 (数据 / 分析 / 决策) 都是"在 T 时刻切一刀"的快照;
本 lens 把快照连成电影: 增长曲线 / 增速排行 / 拐点检测。

⭐ 地基早埋好伏笔: metrics 长表的 captured_at 就是时间轴。每次重采 append 一行新
   captured_at, 同一 (ref_id, metric_name) 多行 = 时间序列。无需改 schema。

诚实边界 (反"虚假完成"): 要产出真实时序洞察, 必须积累 ≥2 个时间点的快照。
   snapshot_count() 先诊断够不够; 不够时如实说"机制就绪但数据不足", 不假装能算。

用法: 作为通用库 import — 函数走通用五表, 被 xhs 分析/用户脚本调用。
"""
from __future__ import annotations

from pathlib import Path

DB = Path(__file__).resolve().parent.parent.parent / "demo.db"


def snapshot_count(con, platform, metric="subs", scope="entity") -> dict:
    """诊断: 多少对象有 ≥2 快照(可算时序) + 数据时间跨度。
    注意: 看的是"几个对象能算增长", 不是全局时间戳去重 (各对象采集时间不同会灌水)。"""
    objs = con.execute(
        "SELECT COUNT(*) FROM (SELECT ref_id FROM metrics "
        "WHERE platform=? AND scope=? AND metric_name=? "
        "GROUP BY ref_id HAVING COUNT(DISTINCT captured_at) >= 2)",
        (platform, scope, metric)).fetchone()[0]
    span = con.execute(
        "SELECT MIN(captured_at), MAX(captured_at) FROM metrics "
        "WHERE platform=? AND scope=? AND metric_name=?",
        (platform, scope, metric)).fetchone()
    return {"objects_with_timeseries": objs, "earliest": span[0], "latest": span[1]}


def series(con, platform, scope, ref_id, metric) -> list[tuple[str, float]]:
    """取某对象某指标的完整时间序列 [(captured_at, value), ...] 按时间排序。"""
    return con.execute(
        "SELECT captured_at, metric_value FROM metrics "
        "WHERE platform=? AND scope=? AND ref_id=? AND metric_name=? "
        "ORDER BY captured_at", (platform, scope, ref_id, metric)).fetchall()


def growth(con, platform, scope, ref_id, metric) -> dict | None:
    """首末两快照的增长 (绝对 + 相对)。需 ≥2 快照, 否则 None。"""
    rows = series(con, platform, scope, ref_id, metric)
    if len(rows) < 2:
        return None
    (t0, v0), (t1, v1) = rows[0], rows[-1]
    abs_g = (v1 or 0) - (v0 or 0)
    rel_g = (abs_g / v0) if v0 else None
    return {"ref_id": ref_id, "from": t0, "to": t1, "v0": v0, "v1": v1,
            "abs_growth": abs_g, "rel_growth": rel_g, "snapshots": len(rows)}


def growth_leaderboard(con, platform, scope, metric, top=10) -> list[dict]:
    """增速排行: 在有 ≥2 快照的对象里, 按相对增长排序。"""
    ids = [r[0] for r in con.execute(
        "SELECT ref_id FROM metrics WHERE platform=? AND scope=? AND metric_name=? "
        "GROUP BY ref_id HAVING COUNT(DISTINCT captured_at) >= 2",
        (platform, scope, metric)).fetchall()]
    out = []
    for rid in ids:
        g = growth(con, platform, scope, rid, metric)
        if g and g["rel_growth"] is not None:
            out.append(g)
    return sorted(out, key=lambda d: d["rel_growth"], reverse=True)[:top]


def inflection(values: list[float]) -> int | None:
    """简单拐点检测: 一阶差分符号翻转的位置 (涨转跌或跌转涨)。需 ≥3 点。"""
    if len(values) < 3:
        return None
    diffs = [values[i + 1] - values[i] for i in range(len(values) - 1)]
    for i in range(1, len(diffs)):
        if diffs[i - 1] * diffs[i] < 0:
            return i
    return None
