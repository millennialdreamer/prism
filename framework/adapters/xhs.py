#!/usr/bin/env python3
"""
xhs.py — 小红书 (XHS) 数据源适配器

把小红书笔记翻译成通用契约 Entity/Item/Metric/Text。
抓取复用现有 xhs skill 内核: cookies + 请求帖子页 → window.__INITIAL_STATE__ 解析。

设计要点:
- 解析层 (parse_initial_state / extract_note / note_to_records) = 纯函数, 不碰网络,
  可用 mock 数据测试; 抓取层 (fetch_*) 需 cookies → Phase 0.3 实测。
- 小红书专精: 收藏数(collect)是核心信号(非点赞) / 笔记类型(image|video) / 话题标签 / 封面。
- 所有用户对象入库前过 compliance.scrub_user 脱敏。

⚠️ interactInfo 字段名(likedCount/collectedCount...)为依据现有 xhs skill 推断,
   Phase 0.3 实测时须核对真实键名 (小红书可能改版)。
"""
from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import yaml

import compliance
from framework.adapter import Entity, Item, Metric, SourceAdapter, Text
from framework.exceptions import AdapterFetchError

PLATFORM = "xhs"

_CFG_PATH = Path(__file__).resolve().parent.parent / "config" / "xhs_selectors.yml"


def load_config(path=None) -> dict:
    """读字段映射配置。小红书改版只改 config/xhs_selectors.yml，不动本文件。
    路径优先级: 显式 path > 环境变量 XHS_SELECTORS_PATH > 默认 _CFG_PATH。"""
    p = path or os.environ.get("XHS_SELECTORS_PATH") or _CFG_PATH
    try:
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"字段映射配置未找到: {p}\n"
            f"请确保 framework/config/xhs_selectors.yml 存在，或设环境变量 XHS_SELECTORS_PATH 指向它。") from None


_CFG = load_config()
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


# ============================================================
# 解析层 — 纯函数, 不碰网络 (可 mock 测)
# ============================================================

def parse_initial_state(html: str, cfg: dict | None = None) -> dict | None:
    """从帖子页 HTML 提取 window.__INITIAL_STATE__ JSON。提取正则来自 config。"""
    cfg = cfg or _CFG
    m = re.search(cfg["initial_state"]["regex"], html, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(1).replace('undefined', 'null'))
    except Exception:
        return None


def _dig(d, path):
    for k in path:
        d = d[k]
    return d


def extract_note(state: dict | None, note_id: str = "", cfg: dict | None = None) -> dict | None:
    """从 __INITIAL_STATE__ 取当前 note。路径来自 config；
    优先 note_id / currentNoteId 定位, 避免取到推荐笔记。"""
    cfg = cfg or _CFG
    ist = cfg["initial_state"]
    try:
        nm = _dig(state, ist["note_map_path"])
        try:
            cur = _dig(state, ist["current_id_path"])
        except (KeyError, TypeError):
            cur = ""
        key = note_id or cur or next(iter(nm))
        if key not in nm:
            key = next(iter(nm))
        return nm[key]['note']
    except (KeyError, StopIteration, TypeError):
        return None


def _num(v):
    """小红书互动数可能是 '1.2万' / '1.2亿' / '999+' 字符串, 归一成 float。"""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        v = v.strip().lstrip('+').rstrip('+').replace(',', '')
        for unit, mult in (('亿', 1e8), ('万', 1e4)):
            if v.endswith(unit):
                try:
                    return float(v[:-1]) * mult
                except ValueError:
                    return None
        try:
            return float(v)
        except ValueError:
            return None
    return None


def note_to_records(note: dict, segment: str = "", category: str = "", cfg: dict | None = None):
    """小红书 note → (Entity 博主, Item 笔记, [Metric] 赞藏评分享, [Text] desc)。已脱敏。"""
    cfg = cfg or _CFG
    clean_user = compliance.scrub_user(note.get('user', {}) or {})
    author_id = clean_user.get('anon_id', '')
    inter = note.get('interactInfo', {}) or {}
    note_id = note.get('noteId') or note.get('id') or ''

    entity = Entity(
        platform=PLATFORM, entity_id=author_id, entity_type="author",
        segment=segment, category=category,
        profile={k: clean_user[k] for k in ('fans', 'follows', 'notes') if k in clean_user})

    img_list = note.get('imageList') or []
    cover = img_list[0].get('urlDefault') if img_list and isinstance(img_list[0], dict) else None
    tags = [t.get('name') for t in (note.get('tagList') or [])
            if isinstance(t, dict) and t.get('name')]
    item = Item(
        platform=PLATFORM, item_id=note_id, entity_id=author_id, item_type="note",
        title=(note.get('title') or '')[:200],
        url=f"https://www.xiaohongshu.com/explore/{note_id}",
        published_at=str(note.get('time') or ''),
        segment=segment, category=category,
        meta={"note_type": note.get('type'), "cover": cover, "tags": tags})    # image | video

    # 小红书核心: collect(收藏) 与 like(点赞) 并列为一级指标
    metrics = []
    for mname, key in cfg["metrics"].items():     # 字段映射来自 config（改版只改 yml）
        val = _num(inter.get(key))
        if val is not None:
            metrics.append(Metric(PLATFORM, "item", note_id, mname, val))

    texts = []
    desc = note.get('desc') or ''
    if desc.strip():
        clean = re.sub(r'#([^#\[]+)\[话题\]#', r'#\1', desc)        # 清理 #xxx[话题]# 标记
        texts.append(Text(PLATFORM, "item", note_id, "desc", clean, author=author_id))

    return entity, item, metrics, texts


# ============================================================
# 抓取层 — 需 cookies (Phase 0.3 实测确认接口形式)
# ============================================================

class XHSAdapter(SourceAdapter):
    platform = PLATFORM
    capabilities = {"entities", "items"}   # comments 待后续扩展

    def __init__(self, cookies_path: str = "~/cookies.json",
                 chrome_profile: str | None = None, rate_limiter=None):
        """cookie 源二选一:
        - chrome_profile: 从本机 Chrome profile 自动读+解密(macOS 便利层, 如 'Default')
        - cookies_path:   手动导出的 cookies.json(通用方式，手动导出)
        chrome_profile 非空时优先用它。"""
        self.cookies_path = os.path.expanduser(cookies_path)
        self.chrome_profile = chrome_profile
        self.rl = rate_limiter or compliance.RateLimiter()

    def _cookie_str(self) -> str:
        if self.chrome_profile:                          # 本机 Chrome profile 自动读+解密
            from framework.chrome_cookies import cookie_str
            return cookie_str(self.chrome_profile, "xiaohongshu", ("web_session", "a1"))
        with open(self.cookies_path) as f:               # 回退: 手动 cookies.json
            return '; '.join(f"{c['name']}={c['value']}" for c in json.load(f))

    def _fetch_html(self, url: str, retries: int = 3) -> str:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        last_err = None
        for attempt in range(retries):
            self.rl.wait()                                          # 慢速率 + 每日上限
            try:
                req = urllib.request.Request(
                    url, headers={"Cookie": self._cookie_str(), "User-Agent": _UA})
                html = urllib.request.urlopen(req, timeout=15, context=ctx).read().decode('utf-8', 'ignore')
                if '__INITIAL_STATE__' not in html and ('登录' in html or 'login' in html.lower()):
                    raise AdapterFetchError("疑似 cookie 失效(被导向登录页)，请重新导出 ~/cookies.json")
                return html
            except RuntimeError:
                raise                                               # cookie 失效不重试，直接抛
            except Exception as e:                                  # noqa: BLE001 网络抖动重试
                last_err = e
                time.sleep(2 ** attempt)                            # 指数退避 1/2/4s
        raise AdapterFetchError(f"抓取失败(重试 {retries} 次): {last_err}")

    def fetch_note_by_url(self, url: str, segment: str = "", category: str = ""):
        """抓单篇笔记 (复用现有 xhs 单帖逻辑) → records。需 cookies。"""
        state = parse_initial_state(self._fetch_html(url))
        note = extract_note(state) if state else None
        return note_to_records(note, segment, category) if note else None

    @staticmethod
    def _detail_url(note_id: str, xsec_token: str = "") -> str:
        """详情页 URL。feed 来的笔记必须带 xsec_token，否则详情页无数据。"""
        u = f"https://www.xiaohongshu.com/explore/{note_id}"
        return f"{u}?xsec_token={xsec_token}&xsec_source=pc_feed" if xsec_token else u

    def fetch_feed(self, segment: str = "", category: str = "", limit: int = 20):
        """抓首页推荐流 → 逐笔记进详情页拿完整指标(含收藏)。

        ⚠️ 关键: feed 列表只给点赞数，**收藏数必须进详情页才有** →
        逐个抓详情(受 RateLimiter 控速防封)。返回 [(Entity, Item, [Metric], [Text]), ...]。
        """
        state = parse_initial_state(self._fetch_html("https://www.xiaohongshu.com/explore"))
        feeds = (state or {}).get("feed", {}).get("feeds", [])[:limit]
        out = []
        for f in feeds:
            nc = f.get("noteCard", {})
            if not nc.get("type"):                       # 跳过占位/广告位
                continue
            nid, token = f.get("id"), f.get("xsecToken", "")
            try:
                note = extract_note(parse_initial_state(self._fetch_html(self._detail_url(nid, token))), nid)
                if note:
                    out.append(note_to_records(note, segment, category))
            except RuntimeError:                         # 每日上限/cookie 失效=致命，别吞(否则静默返回残缺数据)
                raise
            except Exception:                            # noqa: BLE001 单条网络抖动等，跳过不中断整批
                continue
        return out

    def fetch_search(self, keywords: list[str], segment: str = "", category: str = "",
                     limit: int = 20) -> list[tuple[Entity, Item, list[Metric], list[Text]]]:
        """小红书关键词搜索(非仅首页推荐) → 逐笔记进详情页拿完整指标(含收藏)。

        接口: GET https://www.xiaohongshu.com/search_result?keyword={kw}&source=web_search
        解析搜索页 __INITIAL_STATE__ 的 feeds(同首页推荐结构: noteCard + id + xsecToken)。
        多关键词逐个搜，受 RateLimiter 控速。返回 records 列表。
        """
        out: list[tuple[Entity, Item, list[Metric], list[Text]]] = []
        for kw in keywords:
            if len(out) >= limit:
                break
            try:
                url = (f"https://www.xiaohongshu.com/search_result"
                       f"?keyword={urllib.parse.quote(kw)}&source=web_search")
                state = parse_initial_state(self._fetch_html(url))
            except RuntimeError:
                raise                                            # cookie 失效致命
            except Exception as e:                               # noqa: BLE001 搜索页抓取失败跳过该词
                print(f"[xhs] 搜索 '{kw}' 页抓取失败: {e}")
                continue
            feeds = ((state or {}).get("feeds") or (state or {}).get("note", {}).get("feeds")
                     or (state or {}).get("search", {}).get("feeds") or [])[:limit]
            for f in feeds:
                if len(out) >= limit:
                    break
                nc = f.get("noteCard") or f.get("note") or {}
                if not nc.get("type"):                           # 跳过占位/广告位
                    continue
                nid = f.get("id") or (nc.get("id"))
                token = f.get("xsecToken") or (nc.get("xsecToken") or "")
                if not nid:
                    continue
                try:
                    note = extract_note(parse_initial_state(self._fetch_html(self._detail_url(nid, token))), nid)
                    if note:
                        out.append(note_to_records(note, segment, category))
                except RuntimeError:
                    raise
                except Exception:                                # noqa: BLE001 单条抖动跳过
                    continue
        return out[:limit]

    # 博主主页批量抓取 — Phase 0.3 实测确认是 __INITIAL_STATE__ 还是签名 API 后实现
    def fetch_entity(self, seed: dict) -> tuple[Entity, list[Metric]]:
        raise NotImplementedError("博主主页批量抓取待 Phase 0.3 实测 (R1: 可能是签名 API)")

    def fetch_items(self, entity_id: str, limit: int = 20) -> Iterator[tuple[Item, list[Metric]]]:
        raise NotImplementedError("待 Phase 0.3 实测")
