#!/usr/bin/env python3
"""test_analysis.py — Analysis layer tests (collect-rate ranking / distribution / grouping / topics). Uses the real store for writes then analyses. Offline."""
from framework.adapter import Entity, Item, Metric
from framework.analysis import quant, xhs_insights
from framework.store import Store


def _sample(tmp_path):
    """Write 3 xhs notes + like/collect/view metrics, return (con, store)."""
    st = Store(str(tmp_path / "t.db"))
    st.upsert_entity(Entity("xhs", "u1", "author"))
    # (id, note_type, tags, like, collect, view) — collect-rate = collect/like
    specs = [
        ("i1", "normal", ["美食", "探店"], 100, 50, 1000),   # collect-rate 0.5
        ("i2", "video", ["旅游", "风景"], 200, 80, 140),     # collect-rate 0.4
        ("i3", "normal", ["美食", "教程"], 150, 90, 500),    # collect-rate 0.6 — highest
    ]
    for iid, ntype, tags, like, collect, view in specs:
        st.upsert_item(Item("xhs", iid, "u1", "note", meta={"note_type": ntype, "tags": tags}))
        st.add_metric(Metric("xhs", "item", iid, "like_count", like), "2026-01-01T00:00:00+00:00")
        st.add_metric(Metric("xhs", "item", iid, "collect_count", collect), "2026-01-01T00:00:00+00:00")
        st.add_metric(Metric("xhs", "item", iid, "view_count", view), "2026-01-01T00:00:00+00:00")
    return st.con, st


def test_collect_rate_ranking_order_and_value(tmp_path):
    """Collect-rate ranking is in descending order and collect_per_like is calculated correctly (core signal)."""
    con, st = _sample(tmp_path)
    r = xhs_insights.collect_rate_ranking(con, top=10)
    assert [x["item"] for x in r] == ["i3", "i1", "i2"]      # 0.6 > 0.5 > 0.4
    assert abs(r[0]["collect_per_like"] - 0.6) < 1e-6
    assert r[0]["collect"] == 90 and r[0]["like"] == 150
    st.close()


def test_collect_rate_ranking_uses_latest_complete_snapshot(tmp_path):
    """A second capture must not cross-pair old likes with new saves."""
    con, st = _sample(tmp_path)
    st.add_metric(Metric("xhs", "item", "i1", "like_count", 100), "2026-01-02T00:00:00+00:00")
    st.add_metric(Metric("xhs", "item", "i1", "collect_count", 80), "2026-01-02T00:00:00+00:00")
    r = xhs_insights.collect_rate_ranking(con, top=10)
    assert r[0] == {"item": "i1", "collect": 80, "like": 100,
                    "collect_per_like": 0.8, "title": ""}
    assert len([x for x in r if x["item"] == "i1"]) == 1
    st.close()


def test_distribution_n_and_median(tmp_path):
    """Percentile distribution: n and median are correct."""
    con, st = _sample(tmp_path)
    d = quant.distribution(con, "xhs", "view_count", "item")
    assert d is not None
    assert d["n"] == 3
    assert d["median"] == 500   # sorted [140, 500, 1000] → median 500
    st.close()


def test_distribution_none_when_empty(tmp_path):
    """Empty data returns None (not a crash or an empty dict)."""
    st = Store(str(tmp_path / "t.db"))
    assert quant.distribution(st.con, "xhs", "view_count", "item") is None
    st.close()


def test_note_type_compare_groups(tmp_path):
    """Average saves grouped by meta.note_type — fields type/n/avg_collect."""
    con, st = _sample(tmp_path)
    rows = {r["type"]: r for r in xhs_insights.note_type_compare(con, "xhs")}
    assert rows["normal"]["n"] == 2 and rows["normal"]["avg_collect"] == 70   # (50+90)/2
    assert rows["video"]["n"] == 1 and rows["video"]["avg_collect"] == 80
    st.close()


def test_note_type_compare_uses_latest_collect_snapshot(tmp_path):
    """Averages must use one latest collect value per note, not historical rows."""
    con, st = _sample(tmp_path)
    st.add_metric(Metric("xhs", "item", "i1", "collect_count", 150), "2026-01-02T00:00:00+00:00")
    rows = {r["type"]: r for r in xhs_insights.note_type_compare(con, "xhs")}
    assert rows["normal"] == {"type": "normal", "n": 2, "avg_collect": 120}
    st.close()


def test_note_type_compare_falls_back_to_item_type(tmp_path):
    """Rows without meta.note_type (importers, Douyin) group by items.item_type instead."""
    st = Store(str(tmp_path / "t.db"))
    for iid, itype, collect in (("a", "image", 30), ("b", "video", 10), ("c", "image", 50)):
        st.upsert_item(Item("douyin", iid, "u1", itype))
        st.add_metric(Metric("douyin", "item", iid, "collect_count", collect))
    rows = {r["type"]: r for r in xhs_insights.note_type_compare(st.con, "douyin")}
    assert rows["image"]["n"] == 2 and rows["image"]["avg_collect"] == 40
    assert rows["video"]["n"] == 1
    st.close()


def test_topic_frequency(tmp_path):
    """Hashtag frequency count (from meta.tags)."""
    con, st = _sample(tmp_path)
    freq = dict(xhs_insights.topic_frequency(con, "xhs"))
    assert freq["美食"] == 2    # appears in i1 + i3
    st.close()


def test_concentration_default_tiers(tmp_path, monkeypatch):
    """Default cut-offs: head > 300k, mid 30k–300k, tail < 30k."""
    monkeypatch.delenv("PRISM_TIER_HEAD", raising=False)
    monkeypatch.delenv("PRISM_TIER_TAIL", raising=False)
    con, st = _sample(tmp_path)                         # collect 50 / 80 / 90: all tail
    c = quant.concentration(con, "xhs", "collect_count", "item")
    assert c["tiers"] == {"head(>300k)": 0, "mid(30k-300k)": 0, "tail(<30k)": 3}
    assert c["thresholds"] == {"head": 300_000, "tail": 30_000}
    st.close()


def test_concentration_tiers_by_argument(tmp_path):
    """head= / tail= override the cut-offs; labels follow them."""
    con, st = _sample(tmp_path)
    c = quant.concentration(con, "xhs", "collect_count", "item", head=85, tail=60)
    assert c["tiers"] == {"head(>85)": 1, "mid(60-85)": 1, "tail(<60)": 1}
    st.close()


def test_concentration_tiers_by_env(tmp_path, monkeypatch):
    """PRISM_TIER_HEAD / PRISM_TIER_TAIL set the defaults; an argument still wins."""
    monkeypatch.setenv("PRISM_TIER_HEAD", "70")
    monkeypatch.setenv("PRISM_TIER_TAIL", "55")
    con, st = _sample(tmp_path)
    c = quant.concentration(con, "xhs", "collect_count", "item")
    assert c["tiers"] == {"head(>70)": 2, "mid(55-70)": 0, "tail(<55)": 1}
    c = quant.concentration(con, "xhs", "collect_count", "item", head=100)
    assert c["tiers"] == {"head(>100)": 0, "mid(55-100)": 2, "tail(<55)": 1}
    st.close()


def test_concentration_rejects_bad_thresholds(tmp_path, monkeypatch):
    import pytest
    con, st = _sample(tmp_path)
    with pytest.raises(ValueError):
        quant.concentration(con, "xhs", "collect_count", "item", head=10, tail=20)
    monkeypatch.setenv("PRISM_TIER_HEAD", "lots")
    with pytest.raises(ValueError, match="PRISM_TIER_HEAD"):
        quant.concentration(con, "xhs", "collect_count", "item")
    st.close()


def test_tier_labels_shorten_large_numbers():
    assert quant._short(1_500_000) == "1.5M" and quant._short(30_000) == "30k"
    assert quant._short(500) == "500"
