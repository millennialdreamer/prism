#!/usr/bin/env python3
"""
test_xhs_cookies.py — cookie 解密边界 + fetch_feed 异常传播 (回归测试)

全离线: 不碰 Keychain / 网络 / 真实 Chrome profile。
"""
import pytest

from framework import chrome_cookies
from framework.adapters.xhs import XHSAdapter


def test_decrypt_empty_ciphertext_no_indexerror():
    """空密文 / 只剩 'v10' 前缀 → 返回 '' 而非 IndexError。

    修复前: enc=b'v10' 去前缀后为空, AES 解密得 b'', dec[-1] 触发 IndexError。
    """
    key = b"0" * 16                     # 任意 16 字节 AES-128 key
    assert chrome_cookies._decrypt(b"", key) == ""
    assert chrome_cookies._decrypt(b"v10", key) == ""


def test_fetch_feed_reraises_fatal_runtimeerror():
    """详情抓取抛 RuntimeError(每日上限/cookie失效) 必须向上传播，不被 except 静默吞掉。

    修复前: fetch_feed 的 `except Exception: continue` 会吞掉 RateLimiter 的致命
    RuntimeError, 撞限后静默返回残缺数据。
    """
    ad = XHSAdapter.__new__(XHSAdapter)     # 跳过 __init__, 不碰真实 cookies

    feed_html = ('window.__INITIAL_STATE__ = '
                 '{"feed":{"feeds":[{"id":"abc","xsecToken":"t","noteCard":{"type":"normal"}}]}}'
                 '</script>')

    def fake_fetch(url, **kw):
        if url.endswith("explore"):         # feed 列表页正常返回
            return feed_html
        raise RuntimeError("已达每日抓取上限，防封停止")   # 详情页模拟撞限

    ad._fetch_html = fake_fetch
    with pytest.raises(RuntimeError):
        ad.fetch_feed(limit=3)


def test_fetch_feed_skips_single_network_error():
    """单条详情普通网络异常(非 RuntimeError) → 跳过不中断整批，返回成功的部分。"""
    ad = XHSAdapter.__new__(XHSAdapter)
    feed_html = ('window.__INITIAL_STATE__ = '
                 '{"feed":{"feeds":['
                 '{"id":"a","xsecToken":"t","noteCard":{"type":"normal"}},'
                 '{"id":"b","xsecToken":"t","noteCard":{"type":"normal"}}]}}'
                 '</script>')

    def fake_fetch(url, **kw):
        if url.endswith("explore"):
            return feed_html
        raise ConnectionError("网络抖动")   # 普通异常, 应被跳过

    ad._fetch_html = fake_fetch
    assert ad.fetch_feed(limit=3) == []     # 两条都失败但不抛, 返回空列表
