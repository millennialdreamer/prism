#!/usr/bin/env python3
"""
quant.py — Quantitative analysis lens (platform-agnostic statistical view)

Large-sample metadata statistics: distribution, concentration, and cross-segment comparison.

Three core analyses, all operating on the generic metrics table (works across all platforms):
    concentration  — market concentration HHI + head/mid/tail tiers
    distribution   — metric percentiles (how top-heavy / how long the tail)
    cross_segment  — cross-segment comparison (control-group mindset: a single segment tells you nothing)

⭐ Uses MAX(captured_at) to fetch each object's latest snapshot — naturally compatible with
   future multi-snapshot time-series data without schema changes.

Usage: import as a library — functions operate on the 5-table schema, called by xhs analysis
       and user scripts.
"""
from __future__ import annotations

import os
import sqlite3
import statistics

# Default head/mid/tail cut-offs for concentration(). They suit follower or view counts;
# for saves in a small niche pass head=/tail= or set PRISM_TIER_HEAD / PRISM_TIER_TAIL.
TIER_HEAD = 300_000
TIER_TAIL = 30_000


def _env_number(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None


def tier_thresholds(head: float | None = None, tail: float | None = None) -> tuple[float, float]:
    """Resolve (head, tail): explicit argument, else env var PRISM_TIER_HEAD / PRISM_TIER_TAIL,
    else TIER_HEAD / TIER_TAIL. head: values above it are head; tail: values below it are tail."""
    h = head if head is not None else _env_number("PRISM_TIER_HEAD", TIER_HEAD)
    t = tail if tail is not None else _env_number("PRISM_TIER_TAIL", TIER_TAIL)
    if t < 0 or h < t:
        raise ValueError(f"tier thresholds need 0 <= tail <= head, got tail={t}, head={h}")
    return h, t


def _short(v: float) -> str:
    """300000 -> '300k', 1500000 -> '1.5M', 500 -> '500' (for tier labels)."""
    for div, suffix in ((1_000_000, "M"), (1_000, "k")):
        if v >= div:
            return f"{v / div:g}{suffix}"
    return f"{v:g}"


def _latest(con: sqlite3.Connection, platform: str, scope: str,
            metric_name: str, only_ok: bool = True) -> list[tuple[str, float]]:
    """Fetch each ref_id's most recent snapshot value for a metric. only_ok filters out entities with status=error."""
    join_filter = ""
    if only_ok and scope == "entity":
        join_filter = ("JOIN entities e ON e.platform=m.platform AND e.entity_id=m.ref_id "
                       "AND e.status='ok'")
    elif only_ok and scope == "item":
        join_filter = ("JOIN items it ON it.platform=m.platform AND it.item_id=m.ref_id "
                       "AND it.status='ok'")
    sql = f"""
        SELECT m.ref_id, m.metric_value FROM metrics m
        {join_filter}
        JOIN (SELECT ref_id, MAX(captured_at) mx FROM metrics
              WHERE platform=? AND scope=? AND metric_name=? GROUP BY ref_id) t
          ON m.ref_id=t.ref_id AND m.captured_at=t.mx
        WHERE m.platform=? AND m.scope=? AND m.metric_name=?
    """
    args = (platform, scope, metric_name, platform, scope, metric_name)
    return con.execute(sql, args).fetchall()


def concentration(con, platform, metric_name="subs", scope="entity", *,
                  head: float | None = None, tail: float | None = None) -> dict | None:
    """Market concentration: HHI (0–10000) + top3/top10 share + head/mid/tail tier breakdown.

    Tiers: head > `head`, mid `tail`..`head`, tail < `tail`. Defaults 300k / 30k, overridable
    per call or with the env vars PRISM_TIER_HEAD / PRISM_TIER_TAIL. Tier labels show the
    thresholds in use, e.g. "head(>300k)"; the result also carries them as "thresholds"."""
    head, tail = tier_thresholds(head, tail)
    vals = [v for _, v in _latest(con, platform, scope, metric_name) if v and v > 0]
    if not vals:
        return None
    total = sum(vals)
    shares = sorted((v / total for v in vals), reverse=True)
    hhi = round(sum(s * s for s in shares) * 10000)
    hk = f"head(>{_short(head)})"
    mk = f"mid({_short(tail)}-{_short(head)})"
    tk = f"tail(<{_short(tail)})"
    tiers = {hk: 0, mk: 0, tk: 0}
    for v in vals:
        if v > head:
            tiers[hk] += 1
        elif v >= tail:
            tiers[mk] += 1
        else:
            tiers[tk] += 1
    return {"n": len(vals), "HHI": hhi,
            "top3_share": round(sum(shares[:3]), 3),
            "top10_share": round(sum(shares[:10]), 3),
            "median": round(statistics.median(vals)),
            "mean": round(statistics.mean(vals)), "tiers": tiers,
            "thresholds": {"head": head, "tail": tail}}


def distribution(con, platform, metric_name="view_count", scope="item") -> dict | None:
    """Metric distribution: percentiles. Shows how extreme the top end is and how long the tail extends."""
    vals = sorted(v for _, v in _latest(con, platform, scope, metric_name) if v is not None)
    if not vals:
        return None
    def q(p):
        return vals[int(p * (len(vals) - 1))]
    return {"n": len(vals), "min": vals[0], "p25": q(.25), "median": q(.5),
            "p75": q(.75), "p90": q(.9), "p99": q(.99), "max": vals[-1]}


def cross_segment(con, platform, metric_name="view_count", scope="item") -> list[dict]:
    """Cross-segment comparison (control-group mindset). Returns n / mean / median / max per segment."""
    tbl = "items" if scope == "item" else "entities"
    idcol = "item_id" if scope == "item" else "entity_id"
    rows = con.execute(f"""
        SELECT x.segment, m.metric_value
        FROM metrics m
        JOIN {tbl} x ON x.platform=m.platform AND x.{idcol}=m.ref_id AND x.status='ok'
        JOIN (SELECT ref_id, MAX(captured_at) mx FROM metrics
              WHERE platform=? AND scope=? AND metric_name=? GROUP BY ref_id) t
          ON m.ref_id=t.ref_id AND m.captured_at=t.mx
        WHERE m.platform=? AND m.scope=? AND m.metric_name=?
    """, (platform, scope, metric_name, platform, scope, metric_name)).fetchall()
    by_seg: dict[str, list[float]] = {}
    for seg, val in rows:
        if val is None:
            continue
        by_seg.setdefault(seg or "(none)", []).append(val)
    out = []
    for seg, vals in by_seg.items():
        out.append({"segment": seg, "n": len(vals),
                    "mean": round(statistics.mean(vals)),
                    "median": round(statistics.median(vals)),
                    "max": round(max(vals))})
    return sorted(out, key=lambda d: d["mean"], reverse=True)
