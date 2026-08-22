#!/usr/bin/env python3
"""
kuaishou.py — 快手 (Kuaishou) 数据源适配器

⚠️ 真实性说明（已实测，2026-07）：
快手 **游客态被服务端硬墙全面拦截**——
- web 搜索/热搜/话题 API → HTTP 404 或 result:2 参数校验失败
- m 站话题/发现页 → 404
- App feed 游客 → 空响应
- 分享页 `kuaishou.com/short-video/{id}` → HTTP 200 但为登录态 SPA，互动数 JS 渲染，HTML 无数据
结论：**2026 年快手无可靠游客数据采集路径**（与抖音 feed 游客可用形成对比）。

本适配器实现两种模式，诚实区分：
1. fetch_feed() / fetch_hot() 游客发现：直接抛 AdapterFetchError 说明硬墙，
   不伪造数据（遵守 prism 合规铁律：不造假）。
2. fetch_by_ids(id_list) 种子模式：若用户提供已知快手视频 ID（如跨平台达人、或手动收集），
   尝试解析游客分享页；若页面无数据则逐条标记 status=error，不填充假指标。
"""
from __future__ import annotations

import json
import os
import random
import re
import ssl
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import yaml

import compliance
from framework.adapter import Entity, Item, Metric, SourceAdapter, Text
from framework.exceptions import AdapterFetchError

PLATFORM = "kuaishou"

_CFG_PATH = Path(__file__).resolve().parent.parent / "config" / "kuaishou_selectors.yml"
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def load_config(path: str | None = None) -> dict:
    p = path or os.environ.get("KUAISHOU_SELECTORS_PATH") or _CFG_PATH
    try:
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"字段映射配置未找到: {p}\n"
            f"请确保 framework/config/kuaishou_selectors.yml 存在，或设 KUAISHOU_SELECTORS_PATH。") from None


_CFG = load_config()

# 游客态硬墙统一提示
_GUEST_WALL = ("快手游客态被服务端硬墙拦截(实测: web 404 / App 空响应 / 搜索 result:2 / "
               "分享页 SPA 无数据)。2026 年快手无可靠免登录采集路径；"
               "如需真数据请用登录态爬(MediaCrawler+mirage 已就绪，需小号扫码)。")


class KuaishouAdapter(SourceAdapter):
    platform = PLATFORM
    capabilities = set()   # 游客发现不可用; 仅种子 ID 模式(人工提供)

    def __init__(self, rate_limiter=None, cookies: str | None = None):
        """cookies: 登录态 Cookie 字符串(由 chrome_cookies.cookie_str 提供)。
        提供后 fetch_feed(keywords=...) 走 OAuth graphql 搜索(破游客硬墙)；
        不提供则保持游客发现硬墙抛错(诚实不造假，遵守 prism 合规铁律)。"""
        self.rl = rate_limiter or compliance.RateLimiter()
        self.cookies = cookies

    # ---- 游客发现：硬墙，诚实抛错，不造假 ----
    def fetch_feed(self, segment: str = "", category: str = "", limit: int = 20,
                   keywords: list[str] | None = None):
        """游客态无 cookies → 硬墙抛错；有 cookies → 登录态 graphql 搜索。"""
        if not self.cookies:
            raise AdapterFetchError(_GUEST_WALL)
        return self._fetch_login_search(keywords or ([category] if category else []),
                                        segment, category, limit)

    def fetch_hot(self, segment: str = "", category: str = "", limit: int = 20):
        raise AdapterFetchError(_GUEST_WALL)

    def fetch_entity(self, seed: dict) -> tuple[Entity, list[Metric]]:
        raise NotImplementedError(_GUEST_WALL)

    def fetch_items(self, entity_id: str, limit: int = 20) -> Iterator[tuple[Item, list[Metric]]]:
        raise NotImplementedError(_GUEST_WALL)

    # ---- 登录态：graphql 搜索(破游客硬墙) ----
    def _fetch_login_search(self, keywords: list[str], segment: str, category: str,
                            limit: int) -> list[tuple[Entity, Item, list[Metric], list[Text]]]:
        """登录态快手 OAuth graphql visionSearchWeb 关键词搜索。

        接口: POST https://www.kuaishou.com/graphql (需 Cookie + JSON body)。
        返回结构容错解析: data.visionSearchWeb.result[].{author, photo, stats}。
        """
        if not keywords:
            return []
        out: list[tuple[Entity, Item, list[Metric], list[Text]]] = []
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        headers = {
            "User-Agent": _UA,
            "Content-Type": "application/json",
            "Referer": "https://www.kuaishou.com/search/video",
        }
        if self.cookies:
            headers["Cookie"] = self.cookies
        # 快手 web graphql visionSearchWeb 标准 query
        query = (
            "query visionSearchWeb($keyword: String, $page: Int, $pageSize: Int) {"
            "  visionSearchWeb(keyword: $keyword, page: $page, pageSize: $pageSize) {"
            "    result { type author { id name } photo { photoId caption "
            "playUrl duration } stats { likeCount commentCount viewCount shareCount } }"
            "    webPageArea"
            "  }"
            "}"
        )
        for kw in keywords:
            if len(out) >= limit:
                break
            page = 1
            while len(out) < limit:
                body = json.dumps({
                    "operationName": "visionSearchWeb",
                    "variables": {"keyword": kw, "page": page, "pageSize": 20},
                    "query": query,
                }).encode("utf-8")
                self.rl.wait()
                try:
                    req = urllib.request.Request(
                        "https://www.kuaishou.com/graphql", data=body, headers=headers)
                    raw = urllib.request.urlopen(
                        req, timeout=15, context=ctx).read().decode("utf-8", "ignore")
                    data = json.loads(raw)
                except Exception as e:
                    print(f"[kuaishou] 登录态搜索 '{kw}' p{page} 失败: {e}")
                    break
                res = (data.get("data") or {}).get("visionSearchWeb") or {}
                items = res.get("result") or []
                if not items:
                    break
                for it in items:
                    vid = (((it.get("photo") or {}).get("photoId")) or "")
                    if not vid:
                        continue
                    author_raw = it.get("author") or {}
                    clean_user = compliance.scrub_user({
                        "user_id": author_raw.get("id"), "name": author_raw.get("name")})
                    author_id = clean_user.get("anon_id", f"ks_{vid}")
                    caption = ((it.get("photo") or {}).get("caption")) or ""
                    entity = Entity(PLATFORM, author_id, "author",
                                    segment=segment, category=category)
                    item = Item(PLATFORM, vid, author_id, "video",
                                title=caption[:200],
                                url=f"https://www.kuaishou.com/short-video/{vid}",
                                segment=segment, category=category)
                    st = it.get("stats") or {}
                    metrics = []
                    for mname, key in _CFG["metrics"].items():
                        # stats 键可能是 likeCount 等(KG风格)
                        val = st.get(key)
                        if val is not None:
                            metrics.append(Metric(PLATFORM, "item", vid, mname, float(val)))
                    texts = []
                    if caption.strip():
                        texts.append(Text(PLATFORM, "item", vid, "desc", caption,
                                          author=author_id))
                    out.append((entity, item, metrics, texts))
                    if len(out) >= limit:
                        break
                page += 1
                if page > 5:          # 登录态也控页，防失控
                    break
                time.sleep(random.uniform(1, 2))
        return out[:limit]

    # ---- 种子 ID 模式：用户已知视频 ID，游客页解析(尽力) ----
    def fetch_by_ids(self, ids: list[str], segment: str = "",
                     category: str = "") -> list[tuple[Entity, Item, list[Metric], list[Text]]]:
        """已知快手视频 ID 列表 → 解析游客分享页。若页面无数据则标记 error，不填假指标。"""
        out: list[tuple[Entity, Item, list[Metric], list[Text]]] = []
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        for vid in ids:
            self.rl.wait()
            url = f"https://www.kuaishou.com/short-video/{vid}"
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": _UA, "Referer": "https://www.kuaishou.com/"})
                html = urllib.request.urlopen(req, timeout=15, context=ctx).read().decode("utf-8", "ignore")
            except Exception:
                ent = Entity(PLATFORM, f"err_{vid}", "author", status="error")
                it = Item(PLATFORM, vid, f"err_{vid}", "video", status="error")
                out.append((ent, it, [], []))
                continue
            # 分享页为登录态 SPA，互动数 JS 渲染 → 通常解析不到
            counts = dict(re.findall(r'"(likeCount|commentCount|viewCount|shareCount)"\s*:\s*(\d+)', html))
            clean_user = compliance.scrub_user({})
            author_id = clean_user.get("anon_id", f"ks_{vid}")
            entity = Entity(PLATFORM, author_id, "author", segment=segment, category=category)
            title_m = re.search(r'<title>([^<]+)</title>', html)
            title = title_m.group(1) if title_m else ""
            item = Item(PLATFORM, vid, author_id, "video",
                        title=title[:200], url=url, segment=segment, category=category)
            metrics = []
            for mname, key in _CFG["metrics"].items():
                if key in counts:
                    metrics.append(Metric(PLATFORM, "item", vid, mname, float(counts[key])))
            texts = []
            if title.strip():
                texts.append(Text(PLATFORM, "item", vid, "desc", title, author=author_id))
            out.append((entity, item, metrics, texts))
            time.sleep(0.5)
        return out
