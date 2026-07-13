#!/usr/bin/env python3
"""
adapter.py — 数据源适配器接口 + 通用数据契约

核心思想：
    采集层与平台解耦。每个平台 (YouTube/TikTok/小红书/电商…) 写一个
    继承 SourceAdapter 的类，把"平台特定的拉数据逻辑"翻译成统一的
    Entity / Item / Metric / Text 数据契约。落库逻辑 (store.py) 只写一次，
    所有平台共用。

加一个新平台 = 3 步：
    1. 在 framework/adapters/ 新建 xxx.py
    2. 继承 SourceAdapter，实现 fetch_entity + fetch_items (必须)
    3. 按需实现 fetch_comments / fetch_transcript (可选，声明在 capabilities)

数据源抽象层：把各平台数据统一映射到通用五表契约。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass, field

# ============================================================
# 通用数据契约 — 对应 schema.sql 的五张表
# 用 dataclass 而非裸 dict：字段拼写错会在构造时报错，不会静默写错列
# ============================================================

@dataclass
class Entity:
    """频道 / 账号 / 卖家 — 对应 entities 表"""
    platform: str
    entity_id: str
    entity_type: str                       # channel / account / seller
    name: str = ""
    segment: str = ""                      # 语言/地区/研究分段
    category: str = ""                     # 调性/品类
    profile: dict = field(default_factory=dict)   # 平台特定字段 → profile_json
    status: str = "ok"


@dataclass
class Item:
    """视频 / 帖子 / 笔记 / 商品 — 对应 items 表"""
    platform: str
    item_id: str
    entity_id: str
    item_type: str                         # video / post / note / product
    title: str = ""
    url: str = ""
    published_at: str = ""
    segment: str = ""
    category: str = ""
    meta: dict = field(default_factory=dict)      # 平台特定字段 → meta_json
    status: str = "ok"


@dataclass
class Metric:
    """任意数值指标 — 对应 metrics 表 (长表，支持时序)"""
    platform: str
    scope: str                             # entity / item
    ref_id: str
    metric_name: str                       # view_count / like_count / subs …
    metric_value: float


@dataclass
class Text:
    """评论 / 字幕 / 描述 — 对应 texts 表"""
    platform: str
    scope: str                             # entity / item
    ref_id: str
    text_type: str                         # comment / transcript / description
    content: str
    author: str = ""
    lang: str = ""
    extra: dict = field(default_factory=dict)     # 点赞/时间码/回复层级 → extra_json


# ============================================================
# 适配器抽象基类
# ============================================================

class SourceAdapter(ABC):
    """所有平台适配器的基类。

    platform     : 平台标识，会写进每条数据的 platform 列
    capabilities : 本适配器支持哪些采集维度。上层 collector 据此决定能不能跑。
                   合法值: entities / items / comments / transcript
    """
    platform: str = "unknown"
    capabilities: set[str] = set()

    # ---- 必须实现 ----

    @abstractmethod
    def fetch_entity(self, seed: dict) -> tuple[Entity, list[Metric]]:
        """拉单个实体的 profile + 指标。

        seed: 种子信息 (至少含 entity_id / handle，可带 segment/category)
        返回: (Entity, [该实体的快照指标，如 subs/video_count])
        失败时返回 status='error' 的 Entity，不要抛异常吞掉整批。
        """
        ...

    @abstractmethod
    def fetch_items(self, entity_id: str, limit: int = 20
                    ) -> Iterator[tuple[Item, list[Metric]]]:
        """拉某实体的条目 + 各自指标 (生成器，边拉边落库省内存)。

        yield: (Item, [该条目的指标，如 view/like/comment_count])
        """
        ...

    # ---- 可选实现 (默认不支持，子类按需覆盖) ----

    def fetch_comments(self, item_id: str, limit: int = 100) -> list[Text]:
        """拉某条目的评论 (text_type='comment')。"""
        raise NotImplementedError(f"{self.platform} 适配器未实现评论采集")

    def fetch_transcript(self, item_id: str) -> list[Text]:
        """拉某条目的字幕/转写 (text_type='transcript')。"""
        raise NotImplementedError(f"{self.platform} 适配器未实现字幕采集")

    # ---- 工具 ----

    def supports(self, capability: str) -> bool:
        return capability in self.capabilities

    def __repr__(self) -> str:
        caps = ",".join(sorted(self.capabilities)) or "none"
        return f"<{type(self).__name__} platform={self.platform} caps=[{caps}]>"
