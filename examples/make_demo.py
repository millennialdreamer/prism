#!/usr/bin/env python3
"""
make_demo.py — Generate an anonymized demo database

Lets anyone clone the repo and run the full analysis pipeline **without cookies or scraping**
(the "5-minute-to-run" requirement for reviewers).
All data is synthetic and anonymized; it flows through the real adapter→store pipeline into demo.db.

Usage: python3 examples/make_demo.py  →  generates demo.db (safe to commit; already in .gitignore allowlist)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from framework.adapters.xhs import note_to_records  # noqa: E402
from framework.store import Store  # noqa: E402

# Synthetic notes (mirroring Xiaohongshu note structure, entirely fake data)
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
    print("✓ demo.db generated:", store.counts())
    # Quick demo: top notes by collect-rate (RED's core signal)
    rows = store.con.execute("""
        SELECT lk.ref_id, ck.metric_value*1.0/lk.metric_value AS collect_per_like
        FROM metrics lk JOIN metrics ck ON lk.ref_id=ck.ref_id
        WHERE lk.metric_name='like_count' AND ck.metric_name='collect_count'
        ORDER BY collect_per_like DESC LIMIT 3""").fetchall()
    print("  collect-rate (saves/likes) top3:", [(r[0], round(r[1], 2)) for r in rows])
    store.close()


if __name__ == "__main__":
    main()
