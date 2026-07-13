#!/usr/bin/env python3
"""
bilibili.py — B站 (Bilibili) 数据源适配器

把 B站视频翻译成通用契约 Entity/Item/Metric/Text，证明「换平台只写一个 adapter」：
五表 schema、store、四维分析、collect_rate 全部复用，本文件只做「B站 API → 契约」的翻译。

B站优势: 多数 web API 零签名零登录 (公开数据直拿)，无小红书/抖音的反爬负担。

B站专精信号:
- collect_count (favorite): 收藏，同小红书的长尾价值信号
- ⭐ coin_count: 投币，B站独有 —— 用户花硬币的强认可，比点赞稀缺
- danmaku_count: 弹幕，B站独有的实时互动密度

⚠️ 解析层 (video_to_records) = 纯函数，可 mock 测试；抓取层 (fetch_*) 调 B站公开 API。
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.request
from pathlib import Path

import yaml

import compliance
from framework.adapter import Entity, Item, Metric, SourceAdapter, Text
from framework.exceptions import AdapterFetchError

PLATFORM = "bilibili"

_CFG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "bilibili_selectors.yml"
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
_API = "https://api.bilibili.com"


def load_config(path: str | None = None) -> dict:
    """读字段映射配置。B站改版只改 config/bilibili_selectors.yml，不动本文件。"""
    p = path or os.environ.get("BILI_SELECTORS_PATH") or _CFG_PATH
    try:
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"字段映射配置未找到: {p}\n请确保 config/bilibili_selectors.yml 存在，或设 BILI_SELECTORS_PATH。") from None


_CFG = load_config()


# ============================================================
# 解析层 — 纯函数, 不碰网络 (可 mock 测)
# ============================================================

def video_to_records(v: dict, segment: str = "", category: str = "", cfg: dict | None = None):
    """B站视频 dict → (Entity up主, Item 视频, [Metric] 播放/赞/币/藏/分享/评论/弹幕, [Text] 简介)。已脱敏。"""
    cfg = cfg or _CFG
    owner = v.get("owner", {}) or {}
    clean_user = compliance.scrub_user({"user_id": owner.get("mid"), "name": owner.get("name")})
    author_id = clean_user.get("anon_id", "")
    stat = v.get("stat", {}) or {}
    bvid = v.get("bvid") or ""

    entity = Entity(
        platform=PLATFORM, entity_id=author_id, entity_type="up",
        segment=segment, category=category)

    item = Item(
        platform=PLATFORM, item_id=bvid, entity_id=author_id, item_type="video",
        title=(v.get("title") or "")[:200],
        url=f"https://www.bilibili.com/video/{bvid}",
        published_at=str(v.get("pubdate") or ""),
        segment=segment, category=category,
        meta={"cover": v.get("pic"), "tname": v.get("tname"), "duration": v.get("duration")})

    # B站指标: 收藏/投币(独有)/弹幕(独有) 都是一级信号，映射来自 config
    metrics = []
    for mname, key in cfg["metrics"].items():
        val = stat.get(key)
        if val is not None:
            metrics.append(Metric(PLATFORM, "item", bvid, mname, float(val)))

    texts = []
    desc = v.get("desc") or ""
    if desc.strip():
        texts.append(Text(PLATFORM, "item", bvid, "desc", desc, author=author_id))

    return entity, item, metrics, texts


# ============================================================
# 抓取层 — 调 B站公开 API (零签名零登录)
# ============================================================

class BilibiliAdapter(SourceAdapter):
    platform = PLATFORM
    capabilities = {"items"}            # 热门/单视频；up主主页(fetch_items)待 wbi 签名

    def __init__(self, rate_limiter=None):
        self.rl = rate_limiter or compliance.RateLimiter()

    def _fetch_json(self, url: str, retries: int = 3) -> dict:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        last_err = None
        for attempt in range(retries):
            self.rl.wait()
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": _UA, "Referer": "https://www.bilibili.com/"})
                raw = urllib.request.urlopen(req, timeout=15, context=ctx).read().decode("utf-8", "ignore")
                data = json.loads(raw)
                if data.get("code") not in (0, None):     # B站 code!=0 = 失败(如 -412 风控)
                    raise AdapterFetchError(f"B站 API code={data.get('code')}: {data.get('message')}")
                return data
            except RuntimeError:
                raise
            except Exception as e:                          # noqa: BLE001 网络抖动重试
                last_err = e
                time.sleep(2 ** attempt)
        raise AdapterFetchError(f"B站抓取失败(重试 {retries} 次): {last_err}")

    def fetch_popular(self, segment: str = "", category: str = "", limit: int = 20):
        """抓 B站热门视频(零签名零登录) → [(Entity, Item, [Metric], [Text]), ...]。"""
        data = self._fetch_json(f"{_API}/x/web-interface/popular?ps={min(limit, 50)}&pn=1")
        vids = (data.get("data") or {}).get("list", [])[:limit]
        return [video_to_records(v, segment, category) for v in vids]

    def fetch_video(self, bvid: str, segment: str = "", category: str = ""):
        """抓单个视频(view API, 零签名) → records。"""
        data = self._fetch_json(f"{_API}/x/web-interface/view?bvid={bvid}")
        v = data.get("data")
        return video_to_records(v, segment, category) if v else None

    # up主主页批量 — 待 wbi 签名实现(B站 wbi 比抖音 a_bogus 简单很多, 几十行 md5)
    def fetch_entity(self, seed: dict) -> tuple[Entity, list[Metric]]:
        raise NotImplementedError("up主主页待 wbi 签名实现")

    def fetch_items(self, entity_id: str, limit: int = 20):
        raise NotImplementedError("up主投稿列表待 wbi 签名实现")
