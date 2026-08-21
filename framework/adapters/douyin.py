#!/usr/bin/env python3
"""
douyin.py — 抖音 (Douyin) 数据源适配器

把抖音视频翻译成通用契约 Entity/Item/Metric/Text。

⚠️ 真实性说明（已实测，2026-07）：
- 抖音 **web 端关键词搜索** 服务端强制登录（status_code 2483），签名(a_bogus)解决不了账号层。
- 抖音 **App 端 feed** 游客态可用：`aweme.snssdk.com/aweme/v1/feed/` 返回 status=0 + 真实视频。
  → 本适配器使用此路径，零登录零扫码。
- 抖音 App 端 **关键词搜索** 游客态被"软墙"拦截（status=0 但空结果），故不提供搜索，改用
  feed 翻页 + 关键词筛选（category 过滤），足够反推美食赛道内容规律。

设计：
- 解析层 (aweme_to_records) = 纯函数，不碰网络（可 mock 测）。
- 抓取层 (fetch_feed) 调抖音 App feed 游客接口；可选注入 a_bogus 签名提升稳定性。
- 所有用户对象入库前过 compliance.scrub_user 脱敏。
"""
from __future__ import annotations

import json
import os
import random
import ssl
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import yaml

import compliance
from framework.adapter import Entity, Item, Metric, SourceAdapter, Text
from framework.exceptions import AdapterFetchError

PLATFORM = "douyin"

_CFG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "douyin_selectors.yml"

# 抖音 App 游客 UA（实测可用，无需登录）
_UA = "com.ss.android.ugc.aweme/220001 (Linux; U; Android 11)"
_BASE = "https://aweme.snssdk.com/aweme/v1/feed/"


def load_config(path: str | None = None) -> dict:
    p = path or os.environ.get("DOUYIN_SELECTORS_PATH") or _CFG_PATH
    try:
        with open(p, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"字段映射配置未找到: {p}\n"
            f"请确保 config/douyin_selectors.yml 存在，或设 DOUYIN_SELECTORS_PATH。") from None


_CFG = load_config()

# 可选的赛道关键词过滤示例（此处为美食类）; 空列表=不过滤全量
# a_bogus 签名脚本路径（可选）：GPL 依赖不随 Prism 分发，用户自备后用环境变量指向
# export PRISM_DOUYIN_SIGN_JS=/path/to/ab_generate.js
_SIGN_JS = os.environ.get("PRISM_DOUYIN_SIGN_JS", "")
_FOOD_KW = ["吃", "美食", "火锅", "菜", "探店", "餐", "菜市", "小吃", "店",
            "烧烤", "串", "麻辣", "川", "辣", "夜市", "大排档", "做饭", "教程"]


def _match_category(desc: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    return any(k in (desc or "") for k in keywords)


# ============================================================
# 解析层 — 纯函数, 不碰网络 (可 mock 测)
# ============================================================

def aweme_to_records(a: dict, segment: str = "", category: str = "",
                     cfg: dict | None = None) -> tuple[Entity, Item, list[Metric], list[Text]]:
    """抖音 aweme dict → (Entity 作者, Item 视频, [Metric] 赞评转藏, [Text] 标题/文案)。已脱敏。"""
    cfg = cfg or _CFG
    author_raw = a.get("author", {}) or {}
    clean_user = compliance.scrub_user({
        "user_id": author_raw.get("uid") or author_raw.get("unique_id"),
        "name": author_raw.get("nickname"),
    })
    author_id = clean_user.get("anon_id", "")
    aid = a.get("aweme_id") or ""
    st = a.get("statistics", {}) or {}
    desc = a.get("desc", "") or ""

    entity = Entity(
        platform=PLATFORM, entity_id=author_id, entity_type="author",
        segment=segment, category=category,
        profile={k: clean_user[k] for k in ("fans", "follows") if k in clean_user})

    # 视频类型: 1=普通视频, 2=图集, 根据 video 字段判断
    vid_obj = a.get("video", {}) or {}
    is_image = bool(a.get("images")) or a.get("aweme_type") == 68
    item_type = "image" if is_image else "video"

    item = Item(
        platform=PLATFORM, item_id=aid, entity_id=author_id, item_type=item_type,
        title=desc[:200],
        url=f"https://www.douyin.com/video/{aid}",
        published_at=str(a.get("create_time") or ""),
        segment=segment, category=category,
        meta={"cover": (vid_obj.get("origin_cover") or {}).get("url_list", [None])[0],
              "duration": vid_obj.get("duration"),
              "music": (a.get("music", {}) or {}).get("title")})

    metrics = []
    for mname, key in cfg["metrics"].items():
        val = st.get(key)
        if val is not None:
            metrics.append(Metric(PLATFORM, "item", aid, mname, float(val)))

    texts = []
    if desc.strip():
        texts.append(Text(PLATFORM, "item", aid, "desc", desc, author=author_id))

    return entity, item, metrics, texts


# ============================================================
# 抓取层 — 抖音 App feed 游客接口 (零登录)
# ============================================================

class DouyinAdapter(SourceAdapter):
    platform = PLATFORM
    capabilities = {"items"}   # feed 游客；entity 批量待签名完善

    def __init__(self, rate_limiter=None, category_keywords: list[str] | None = None,
                 sign: bool = False, cookies: str | None = None):
        """category_keywords: 非空则只保留命中关键词的视频(按赛道过滤)。
        sign: 是否对 feed URL 注入 a_bogus 签名(默认 False，游客接口实测无需签名即可返回)。
        cookies: 登录态 Cookie 字符串(由 chrome_cookies.cookie_str 提供)，注入后走登录态
                 feed —— 返回更稳定更多(解决游客态空返回)。为空则保持游客态零登录。"""
        self.rl = rate_limiter or compliance.RateLimiter()
        self.cat_kw = category_keywords if category_keywords is not None else _FOOD_KW
        self.sign = sign
        self.cookies = cookies

    def _build_url(self, max_cursor: int, count: int = 20) -> str:
        # 登录态追加 is_login=1(抖音据此返回个性化+更全的 feed)
        params = (f"device_platform=android&version_name=22.0.0&channel=googleplay"
                  f"&app_name=aweme&max_cursor={max_cursor}&count={count}"
                  f"&feed_style=1&touchscreen=1")
        if self.cookies:
            params += "&is_login=1"
        url = f"{_BASE}?{params}"
        if self.sign:
            url = self._sign_url(url)
        return url

    def _sign_url(self, url: str) -> str:
        """可选：注入 a_bogus 签名（需用户自备 ab_generate.js，见 PRISM_DOUYIN_SIGN_JS）。

        加固：RELEASE 模式下 ab_generate.js 的 stdout 应为纯签名；此处再取最后一行 +
        只保留 base64url 安全字符，防调试日志污染（历史 bug：DEBUG 模式把 rc4/digest
        日志打进 stdout 导致 URL 含控制字符）。
        """
        if not _SIGN_JS:          # 未配置签名脚本 → 跳过签名（游客接口通常无需签名）
            return url
        try:
            import subprocess, tempfile, re as _re
            ts = str(int(time.time() * 1000))
            uri = _re.sub(r"^https?://[^/]+", "", url)
            script = (
                # polyfill: ab_generate.js 在原浏览器环境跑，纯 node 缺 window/navigator/screen
                "global.window = global;\n"
                "global.screen = {width:2560,height:1440,availWidth:2560,availHeight:1392,sizeWidth:2560,sizeHeight:1440};\n"
                "global.navigator = {userAgent:'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
                " (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36', platform:'Win32', vendorSubs:{}};\n"
                "global.performance = global.performance || {now: () => Date.now()};\n"
                f"const {{makeABogus}}=require({_SIGN_JS!r});"
                f"console.log(makeABogus({uri!r},{ts!r}));")
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
                f.write(script); tmp = f.name
            out = subprocess.run(["node", tmp], capture_output=True, text=True, timeout=30)
            os.unlink(tmp)
            # 取最后非空行（签名应在末行），再过滤非 base64url 字符
            lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
            ab = lines[-1] if lines else ""
            ab = _re.sub(r"[^A-Za-z0-9_\-=]", "", ab)
            if ab:
                return f"{url}&a_bogus={ab}&ts={ts}"
        except Exception:
            pass
        return url

    def _fetch_json(self, url: str, retries: int = 3) -> dict:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        last_err = None
        headers = {"User-Agent": _UA, "Passport-SDK-Version": "11"}
        if self.cookies:                      # 登录态: 注入 Cookie header
            headers["Cookie"] = self.cookies
        for attempt in range(retries):
            self.rl.wait()
            try:
                req = urllib.request.Request(url, headers=headers)
                raw = urllib.request.urlopen(req, timeout=15, context=ctx).read().decode("utf-8", "ignore")
                data = json.loads(raw)
                if data.get("status_code", 0) not in (0, None):
                    raise AdapterFetchError(f"抖音 feed status_code={data.get('status_code')}")
                return data
            except RuntimeError:
                raise
            except Exception as e:                       # noqa: BLE001
                last_err = e
                time.sleep(2 ** attempt)
        raise AdapterFetchError(f"抖音 feed 抓取失败(重试 {retries} 次): {last_err}")

    def fetch_feed(self, segment: str = "", category: str = "", limit: int = 40,
                   max_pages: int = 30) -> list[tuple[Entity, Item, list[Metric], list[Text]]]:
        """抓抖音 App feed 游客态 → 按关键词筛选美食类 → 落库用 records 列表。

        limit: 目标记录数(命中关键词后)。max_pages: 最多翻几页防失控。
        """
        out: list[tuple[Entity, Item, list[Metric], list[Text]]] = []
        seen: set[str] = set()
        cursor = 0
        for _ in range(max_pages):
            if len(out) >= limit:
                break
            try:
                data = self._fetch_json(self._build_url(cursor))
            except AdapterFetchError:
                raise
            except Exception as e:
                print(f"[douyin] page err: {e}")
                time.sleep(2)
                continue
            aw = data.get("aweme_list", []) or []
            for a in aw:
                aid = a.get("aweme_id")
                if not aid or aid in seen:
                    continue
                seen.add(aid)
                desc = a.get("desc", "")
                if not _match_category(desc, self.cat_kw):
                    continue
                out.append(aweme_to_records(a, segment, category))
                if len(out) >= limit:
                    break
            if not data.get("has_more"):
                break
            cursor = data.get("max_cursor", 0)
            time.sleep(random.uniform(0.5, 1.5))
        return out[:limit]

    # 实体批量抓取 — 抖音游客无可靠 up 主列表接口，标注未实现
    def fetch_entity(self, seed: dict) -> tuple[Entity, list[Metric]]:
        raise NotImplementedError("抖音 up 主批量抓取需签名+登录态，游客态未实现 (good first issue)")

    def fetch_items(self, entity_id: str, limit: int = 20) -> Iterator[tuple[Item, list[Metric]]]:
        raise NotImplementedError("抖音 up 主投稿列表游客态未实现 (good first issue)")

    def fetch_by_ids(self, ids: list[str], segment: str = "", category: str = "") \
            -> list[tuple[Entity, Item, list[Metric], list[Text]]]:
        """单条视频详情(收藏/评论/分享完整 statistics) → 落库 records。

        接口: aweme/v1/aweme/detail/ (单条 aweme_detail)。
        ⚠️ 游客态该接口通常被软墙(空返回)，需登录态 cookies 才能稳定拿到完整指标；
        故在 cookies 注入前提下调用(构造器传 cookies)。解析复用 aweme_to_records。
        """
        out: list[tuple[Entity, Item, list[Metric], list[Text]]] = []
        for vid in ids:
            try:
                url = (f"https://aweme.snssdk.com/aweme/v1/aweme/detail/"
                       f"?aweme_id={vid}&device_platform=android&version_name=22.0.0"
                       f"&channel=googleplay&app_name=aweme")
                if self.sign:
                    url = self._sign_url(url)
                data = self._fetch_json(url)
                a = data.get("aweme_detail")
                if not a:
                    print(f"[douyin] detail 空返回(可能需登录态): {vid}")
                    continue
                out.append(aweme_to_records(a, segment, category))
            except AdapterFetchError:
                raise
            except Exception as e:                       # noqa: BLE001 单条失败跳过
                print(f"[douyin] detail 失败 {vid}: {e}")
                continue
        return out
