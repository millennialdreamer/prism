#!/usr/bin/env python3
"""
exceptions.py — Prism 异常层次。

所有 Prism 主动抛出的错误都继承 PrismError，调用方可以 `except PrismError` 一网打尽，
也可以精确捕获子类做不同处理。

⭐ PrismError 继承 RuntimeError —— 向后兼容: 既有 `except RuntimeError` 的代码/测试照常工作，
   同时新代码能用语义化的子类。
"""
from __future__ import annotations


class PrismError(RuntimeError):
    """所有 Prism 错误的基类。"""


class AdapterFetchError(PrismError):
    """抓取失败: 网络错误 / cookie 失效 / 平台风控。"""


class ConfigError(PrismError):
    """配置问题: 字段映射文件缺失 / 格式错误。"""


class RateLimitError(PrismError):
    """触达速率 / 每日抓取上限 (防封主动停止)。"""
