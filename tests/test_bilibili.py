#!/usr/bin/env python3
"""test_bilibili.py — B站 adapter 解析层 + 抓取层异常 (离线，不连网络)。"""
import pytest

import framework.adapters.bilibili as bm
from framework.adapters.bilibili import BilibiliAdapter, video_to_records


def _video():
    return {
        "bvid": "BV1xx411c7", "title": "测试视频", "desc": "视频简介", "pubdate": 1700000000,
        "pic": "https://x.jpg", "tname": "游戏", "duration": 100,
        "owner": {"mid": 12345, "name": "测试up主"},
        "stat": {"view": 1000, "like": 100, "coin": 50, "favorite": 80,
                 "share": 10, "reply": 20, "danmaku": 30},
    }


def test_video_to_records_fields():
    """B站 video → 五表契约，字段映射正确(含 B站独有 coin/danmaku)。"""
    _, item, mets, txts = video_to_records(_video(), "热门", "综合")
    assert item.platform == "bilibili"
    assert item.item_id == "BV1xx411c7"
    assert item.url == "https://www.bilibili.com/video/BV1xx411c7"
    m = {x.metric_name: x.metric_value for x in mets}
    assert m["view_count"] == 1000
    assert m["collect_count"] == 80    # favorite → 收藏(核心信号，与小红书同名指标)
    assert m["coin_count"] == 50       # B站独有: 投币
    assert m["danmaku_count"] == 30    # B站独有: 弹幕
    assert len(txts) == 1              # desc


def test_video_to_records_anonymizes_owner():
    """up主入库前脱敏: 原始 mid 不落库，只留不可逆 anon_id。"""
    ent, _, _, _ = video_to_records(_video())
    assert ent.entity_id                       # 有 anon_id
    assert "12345" not in ent.entity_id        # 原始 mid 不出现
    assert ent.entity_type == "up"


def test_fetch_json_raises_on_bili_error_code(monkeypatch):
    """B站 code!=0 (风控 -412 等) 抛 RuntimeError，不静默吞返回空。"""
    ad = BilibiliAdapter.__new__(BilibiliAdapter)
    ad.rl = type("_RL", (), {"wait": lambda self: None})()

    class _Resp:
        def read(self):
            return b'{"code":-412,"message":"rate-limited"}'

    monkeypatch.setattr(bm.urllib.request, "urlopen", lambda *a, **k: _Resp())
    with pytest.raises(RuntimeError):
        ad._fetch_json("https://api.bilibili.com/x")
