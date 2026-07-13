#!/usr/bin/env python3
"""test_analysis.py — 分析层测试 (收藏率排行 / 分布 / 分组 / 话题)。用真实 store 落库后分析。离线。"""
from framework.adapter import Entity, Item, Metric
from framework.analysis import quant, xhs_insights
from framework.store import Store


def _sample(tmp_path):
    """落 3 个 xhs 笔记 + like/collect/view 指标，返回 (con, store)。"""
    st = Store(str(tmp_path / "t.db"))
    st.upsert_entity(Entity("xhs", "u1", "author"))
    # (id, note_type, tags, like, collect, view) — 收藏率 = collect/like
    specs = [
        ("i1", "normal", ["美食", "探店"], 100, 50, 1000),   # 0.5
        ("i2", "video", ["旅游", "风景"], 200, 80, 140),     # 0.4
        ("i3", "normal", ["美食", "教程"], 150, 90, 500),    # 0.6 最高
    ]
    for iid, ntype, tags, like, collect, view in specs:
        st.upsert_item(Item("xhs", iid, "u1", "note", meta={"note_type": ntype, "tags": tags}))
        st.add_metric(Metric("xhs", "item", iid, "like_count", like))
        st.add_metric(Metric("xhs", "item", iid, "collect_count", collect))
        st.add_metric(Metric("xhs", "item", iid, "view_count", view))
    return st.con, st


def test_collect_rate_ranking_order_and_value(tmp_path):
    """收藏率降序 + collect_per_like 计算正确 (核心信号)。"""
    con, st = _sample(tmp_path)
    r = xhs_insights.collect_rate_ranking(con, top=10)
    assert [x["item"] for x in r] == ["i3", "i1", "i2"]      # 0.6 > 0.5 > 0.4
    assert abs(r[0]["collect_per_like"] - 0.6) < 1e-6
    assert r[0]["collect"] == 90 and r[0]["like"] == 150
    st.close()


def test_distribution_n_and_median(tmp_path):
    """分位数：n + 中位数正确。"""
    con, st = _sample(tmp_path)
    d = quant.distribution(con, "xhs", "view_count", "item")
    assert d is not None
    assert d["n"] == 3
    assert d["median"] == 500   # 排序 140/500/1000 → 中位 500
    st.close()


def test_distribution_none_when_empty(tmp_path):
    """无数据返回 None (不是崩或空 dict)。"""
    st = Store(str(tmp_path / "t.db"))
    assert quant.distribution(st.con, "xhs", "view_count", "item") is None
    st.close()


def test_note_type_compare_groups(tmp_path):
    """按 meta.note_type 分组平均收藏 — 字段 type/n/avg_collect。"""
    con, st = _sample(tmp_path)
    rows = {r["type"]: r for r in xhs_insights.note_type_compare(con, "xhs")}
    assert rows["normal"]["n"] == 2 and rows["normal"]["avg_collect"] == 70   # (50+90)/2
    assert rows["video"]["n"] == 1 and rows["video"]["avg_collect"] == 80
    st.close()


def test_topic_frequency(tmp_path):
    """话题标签高频统计 (从 meta.tags)。"""
    con, st = _sample(tmp_path)
    freq = dict(xhs_insights.topic_frequency(con, "xhs"))
    assert freq["美食"] == 2    # i1 + i3
    st.close()
