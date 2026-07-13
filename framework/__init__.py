"""通用调研框架 — 平台无关地基。

加新平台见 adapters/ ；落库统一走 store.Store ；数据契约见 adapter 。
"""
from .adapter import Entity, Item, Metric, SourceAdapter, Text
from .store import Store

__all__ = ["SourceAdapter", "Entity", "Item", "Metric", "Text", "Store"]
