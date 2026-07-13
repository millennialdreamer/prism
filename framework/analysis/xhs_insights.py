#!/usr/bin/env python3
"""
xhs_insights.py — 小红书专精分析 (Phase 2)

走通用五表，封装小红书特有的分析视角:
- collect_rate_ranking: 收藏率排行(collect/like) ⭐小红书核心，找高价值内容
- note_type_compare:    图文 vs 视频 平均收藏对比
- topic_frequency:      话题标签高频统计

可用 demo.db(脱敏假数据) 开发验证；cookies 来了把 con 换成你自己的数据库路径即可。
跑法: python3 -m framework.analysis.xhs_insights   (用 demo.db 演示)
"""
from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path


def collect_rate_ranking(con, platform="xhs", top=10):
    """收藏率排行 (collect/like)。小红书核心: 收藏率高 = '有用/想复看' = 长尾价值。"""
    rows = con.execute("""
        SELECT lk.ref_id, ck.metric_value AS collect, lk.metric_value AS likes,
               ck.metric_value*1.0/lk.metric_value AS collect_per_like
        FROM metrics lk JOIN metrics ck
          ON lk.platform=ck.platform AND lk.ref_id=ck.ref_id
        WHERE lk.platform=? AND lk.metric_name='like_count'
          AND ck.metric_name='collect_count' AND lk.metric_value>0
        ORDER BY collect_per_like DESC LIMIT ?""", (platform, top)).fetchall()
    return [{"item": r[0], "collect": int(r[1]), "like": int(r[2]),
             "collect_per_like": round(r[3], 2)} for r in rows]


def note_type_compare(con, platform="xhs"):
    """图文 vs 视频: 各类型平均收藏对比 (两种笔记分发逻辑不同)。"""
    rows = con.execute("""
        SELECT json_extract(i.meta_json,'$.note_type') AS ntype,
               COUNT(DISTINCT i.item_id) AS n, AVG(ck.metric_value) AS avg_collect
        FROM items i JOIN metrics ck
          ON ck.platform=i.platform AND ck.ref_id=i.item_id AND ck.metric_name='collect_count'
        WHERE i.platform=? GROUP BY ntype""", (platform,)).fetchall()
    return [{"type": r[0], "n": r[1], "avg_collect": round(r[2] or 0)} for r in rows]


def topic_frequency(con, platform="xhs", top=10):
    """话题标签高频统计 (从 items.meta_json.tags)。"""
    c = Counter()
    for (meta,) in con.execute("SELECT meta_json FROM items WHERE platform=?", (platform,)):
        for t in (json.loads(meta or '{}').get('tags') or []):
            c[t] += 1
    return c.most_common(top)


if __name__ == "__main__":
    db = Path(__file__).resolve().parent.parent.parent / "demo.db"
    con = sqlite3.connect(str(db))
    print("=== 小红书专精分析 (demo.db 演示) ===")
    print("\n① 收藏率排行 top5 (collect/like · 小红书核心):")
    for r in collect_rate_ranking(con, top=5):
        print(f"   {r['item']}: 收藏 {r['collect']} / 赞 {r['like']} = {r['collect_per_like']}")
    print("\n② 图文 vs 视频 (平均收藏):")
    for r in note_type_compare(con):
        print(f"   {r['type']}: n={r['n']}, 平均收藏={r['avg_collect']}")
    print("\n③ 话题高频 top5:")
    for tag, n in topic_frequency(con, top=5):
        print(f"   #{tag}: {n} 篇")

    from framework.analysis import quant  # 通用分析层对 xhs 同样适用(走通用五表)
    print("\n④ 通用定量 lens (quant, 跨平台复用):")
    d = quant.distribution(con, "xhs", "collect_count", "item")
    c = quant.concentration(con, "xhs", "collect_count", "item")
    if d and c:
        print(f"   收藏分布: 中位 {d['median']:.0f} / p90 {d['p90']:.0f} / max {d['max']:.0f}")
        print(f"   收藏集中度: HHI={c['HHI']} top3占比={c['top3_share']}")

    con.close()
    print("\n✓ 专精分析(收藏率/类型/话题) + 通用分析(quant) 全部可用 (demo.db 验证)")
