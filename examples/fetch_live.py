#!/usr/bin/env python3
"""
fetch_live.py — 端到端真实抓取 demo (macOS 本机: 已登录小红书的 Chrome profile 自动读 cookies)

流程: cookies 自动解密 → 抓首页推荐流 → 逐详情拿收藏 → 落五表 → 跑专精分析。
跑法: python3 examples/fetch_live.py

⚠️ 本脚本用 chrome_profile='Default' (本机已登录小红书的 Chrome profile)，是 macOS 便利演示。
   通用环境 (别人 / CI) 请改 XHSAdapter(cookies_path='cookies.json')。
   你自己的数据库 research.db 已被 .gitignore 拦，不会误提交。
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from framework.adapters.xhs import XHSAdapter  # noqa: E402
from framework.analysis import xhs_insights  # noqa: E402
from framework.store import Store  # noqa: E402

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(_ROOT, "research.db")


def main(limit: int = 10):
    print("=== 小红书端到端真实抓取 (本机已登录小红书的 Chrome profile, 全自动) ===")
    ad = XHSAdapter(chrome_profile="Default")
    print(f"抓首页推荐流 + 逐详情拿收藏 (控速 3-6s/条防封, 约 {limit*5}s)...")
    records = ad.fetch_feed(segment="首页推荐", category="综合", limit=limit)
    print(f"✓ 抓到 {len(records)} 条完整笔记 (含收藏)")
    if not records:
        print("✗ 没抓到，检查本机 Chrome profile 的小红书登录态")
        return

    st = Store(DB)
    for ent, item, metrics, texts in records:
        st.upsert_entity(ent)
        st.upsert_item(item)
        st.add_metrics(metrics)
        for t in texts:
            st.add_text(t)
    print("落库五表:", st.counts())
    st.close()

    con = sqlite3.connect(DB)
    print("\n① 收藏率排行 top5 (collect/like · 小红书核心信号):")
    for r in xhs_insights.collect_rate_ranking(con, top=5):
        row = con.execute("SELECT title FROM items WHERE item_id=?", (r["item"],)).fetchone()
        title = (row[0] if row else "")[:18]
        print(f"   收藏{r['collect']:>5}/赞{r['like']:>6} = {r['collect_per_like']:>5}  {title}")
    print("\n② 图文 vs 视频 (平均收藏):")
    for r in xhs_insights.note_type_compare(con):
        print(f"   {str(r['type']):6}: n={r['n']}, 平均收藏={r['avg_collect']}")
    print("\n③ 话题标签高频 top5:")
    topics = xhs_insights.topic_frequency(con, top=5)
    if topics:
        for tag, n in topics:
            print(f"   #{tag}: {n} 篇")
    else:
        print("   (本批推荐流笔记多无显式话题标签)")
    con.close()
    print("\n✓ 端到端真数据跑通: 本机 Chrome cookies 自动读 → 抓取 → 五表 → 专精分析")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 10)
