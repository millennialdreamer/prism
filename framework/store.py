#!/usr/bin/env python3
"""
store.py — 通用落库层

把 adapter.py 的数据契约 (Entity/Item/Metric/Text) 写进 schema.sql 的通用表。
所有平台共用这一套写入逻辑：adapter 负责"翻译"，store 负责"落地"。

- 实体/条目：INSERT OR REPLACE (主键 platform+id，重采覆盖)
- 指标/文本/特征：追加 (带时间戳，天然支持多快照/多条)
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .adapter import Entity, Item, Metric, Text

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, db_path: str | Path):
        self.con = sqlite3.connect(str(db_path), isolation_level=None)  # autocommit
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

    # ---- 实体 / 条目：覆盖式 ----

    def upsert_entity(self, e: Entity, captured_at: str | None = None) -> None:
        self.con.execute(
            """INSERT OR REPLACE INTO entities
               (platform, entity_id, entity_type, name, segment, category,
                profile_json, status, captured_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (e.platform, e.entity_id, e.entity_type, e.name, e.segment, e.category,
             json.dumps(e.profile, ensure_ascii=False), e.status,
             captured_at or now_iso()),
        )

    def upsert_item(self, it: Item, captured_at: str | None = None) -> None:
        self.con.execute(
            """INSERT OR REPLACE INTO items
               (platform, item_id, entity_id, item_type, title, url, published_at,
                segment, category, meta_json, status, captured_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (it.platform, it.item_id, it.entity_id, it.item_type, it.title, it.url,
             it.published_at, it.segment, it.category,
             json.dumps(it.meta, ensure_ascii=False), it.status,
             captured_at or now_iso()),
        )

    # ---- 指标 / 文本：追加式 (带时间戳) ----

    def add_metric(self, m: Metric, captured_at: str | None = None) -> None:
        if m.metric_value is None:
            return  # 拿不到的指标不落空行
        self.con.execute(
            """INSERT INTO metrics
               (platform, scope, ref_id, metric_name, metric_value, captured_at)
               VALUES (?,?,?,?,?,?)""",
            (m.platform, m.scope, m.ref_id, m.metric_name, float(m.metric_value),
             captured_at or now_iso()),
        )

    def add_metrics(self, ms: list[Metric], captured_at: str | None = None) -> None:
        ts = captured_at or now_iso()
        for m in ms:
            self.add_metric(m, ts)

    def add_text(self, t: Text, captured_at: str | None = None) -> None:
        self.con.execute(
            """INSERT INTO texts
               (platform, scope, ref_id, text_type, author, content, lang,
                extra_json, captured_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (t.platform, t.scope, t.ref_id, t.text_type, t.author, t.content, t.lang,
             json.dumps(t.extra, ensure_ascii=False), captured_at or now_iso()),
        )

    def add_feature(self, platform: str, scope: str, ref_id: str,
                    feature_set: str, feature: dict, source: str) -> None:
        self.con.execute(
            """INSERT INTO features
               (platform, scope, ref_id, feature_set, feature_json, source, analyzed_at)
               VALUES (?,?,?,?,?,?,?)""",
            (platform, scope, ref_id, feature_set,
             json.dumps(feature, ensure_ascii=False), source, now_iso()),
        )

    # ---- 工具 ----

    def counts(self) -> dict[str, int]:
        out = {}
        for t in ("entities", "items", "metrics", "texts", "features"):
            out[t] = self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return out

    def close(self) -> None:
        self.con.close()
