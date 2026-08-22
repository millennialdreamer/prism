#!/usr/bin/env python3
"""
make_demo.py — 生成脱敏 demo 数据库

让人 clone 仓库后**无需 cookie、无需抓取**即可跑通分析链路 (评审要求的"5分钟跑通")。
数据全为虚构脱敏假数据, 走真实 adapter→store 管道, 落进 demo.db。

跑法: python3 examples/make_demo.py  →  生成 demo.db (可提交, 已在 .gitignore 白名单)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from framework.adapters.xhs import note_to_records  # noqa: E402
from framework.store import Store  # noqa: E402

# 虚构假笔记 (模拟小红书 note 结构, 纯假数据)
DEMO_NOTES = [
    {"noteId": f"demo{i:02d}", "type": ["image", "video"][i % 2],
     "title": f"示例笔记 {i} · 干货分享", "desc": f"正文内容 {i} #美食[话题]# #探店[话题]#",
     "time": 1700000000 + i * 86400,
     "user": {"userId": f"u{i % 5}", "nickname": f"虚构博主{i % 5}", "fans": 1000 * (i % 5 + 1)},
     "interactInfo": {"likedCount": str(100 * (i + 1)), "collectedCount": str(220 * (i + 1)),
                      "commentCount": str(10 * (i + 1)), "shareCount": str(5 * i)},
     "imageList": [{"urlDefault": f"http://demo.local/cover{i}.jpg"}],
     "tagList": [{"name": "美食"}, {"name": "探店"}]}
    for i in range(20)
]


def main():
    db = os.path.join(os.path.dirname(__file__), "..", "framework", "demo.db")
    if os.path.exists(db):
        os.remove(db)
    store = Store(db)
    for note in DEMO_NOTES:
        e, it, mets, txts = note_to_records(note, segment="zh", category="lifestyle")
        store.upsert_entity(e)
        store.upsert_item(it)
        store.add_metrics(mets)
        for t in txts:
            store.add_text(t)
    print("✓ demo.db 生成:", store.counts())
    # 顺带演示: 收藏率最高的笔记 (小红书核心信号)
    rows = store.con.execute("""
        SELECT lk.ref_id, ck.metric_value*1.0/lk.metric_value AS collect_per_like
        FROM metrics lk JOIN metrics ck ON lk.ref_id=ck.ref_id
        WHERE lk.metric_name='like_count' AND ck.metric_name='collect_count'
        ORDER BY collect_per_like DESC LIMIT 3""").fetchall()
    print("  收藏/点赞比 top3:", [(r[0], round(r[1], 2)) for r in rows])
    store.close()


if __name__ == "__main__":
    main()
