-- ============================================================
-- 通用调研框架 Schema v1
-- ============================================================
-- 设计目标：
--   1. 平台无关        — 同一套表装 YouTube / TikTok / 小红书 / 电商 任意平台
--   2. 跨平台可对比     — 所有表带 platform 前缀，一条 SQL 横跨多平台
--   3. 数据维度可插拔   — 元数据 / 评论 / 字幕 / 视觉 分别落不同表，按需采集
--   4. 支持时序        — metrics 长表带时间戳，同一指标多快照 = 时间序列
--   5. 反垃圾行        — status 列，失败/删除实体不污染主查询
--
-- 通用五表 schema：entities / items / metrics / texts / features。
-- 一套通用列适配任意平台，避免采集逻辑与单一平台死耦合。
-- ============================================================


-- ──────────────────────────────────────────────
-- entities — 实体：频道 / 账号 / 卖家 / 作者
-- 平台无关的"主体"。原 channels 表的通用化。
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS entities (
    platform     TEXT NOT NULL,        -- youtube / tiktok / xhs / bilibili / amazon ...
    entity_id    TEXT NOT NULL,        -- 平台内唯一标识 (handle / uid / store_id)
    entity_type  TEXT NOT NULL,        -- channel / account / seller / author
    name         TEXT,                 -- 显示名
    segment      TEXT,                 -- 研究分段 (原 lang：语言/地区，可自定义)
    category     TEXT,                 -- 调性/品类 (原 vibe)
    profile_json TEXT,                 -- 平台特定字段塞这里 (description/subs/创建时间…)
    status       TEXT DEFAULT 'ok',    -- ok / error / deleted (反垃圾行：主查询 WHERE status='ok')
    captured_at  TEXT,                 -- 本条采集时间
    PRIMARY KEY (platform, entity_id)
);


-- ──────────────────────────────────────────────
-- items — 条目：视频 / 帖子 / 笔记 / 商品
-- 平台无关的"内容单元"。原 videos 表的通用化。
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS items (
    platform     TEXT NOT NULL,
    item_id      TEXT NOT NULL,
    entity_id    TEXT,                 -- 所属实体 (频道/账号)
    item_type    TEXT NOT NULL,        -- video / post / note / product
    title        TEXT,
    url          TEXT,
    published_at TEXT,
    segment      TEXT,
    category     TEXT,
    meta_json    TEXT,                 -- 平台特定字段 (duration/tags/thumbnail_url…)
    status       TEXT DEFAULT 'ok',
    captured_at  TEXT,
    PRIMARY KEY (platform, item_id)
);


-- ──────────────────────────────────────────────
-- metrics — 指标：长表 EAV + 时间戳
-- 播放/点赞/评论数/订阅数… 任意数值指标。
-- ⭐ 长表设计的红利：同一 (ref_id, metric_name) 多个 captured_at = 时间序列
--    → 天然支持时序分析所需的历史快照积累
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS metrics (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    platform     TEXT NOT NULL,
    scope        TEXT NOT NULL,        -- entity / item (这条指标挂在谁身上)
    ref_id       TEXT NOT NULL,        -- 对应 entities.entity_id 或 items.item_id
    metric_name  TEXT NOT NULL,        -- view_count / like_count / subs / comment_count …
    metric_value REAL,
    captured_at  TEXT NOT NULL         -- 必填：时序的时间轴
);


-- ──────────────────────────────────────────────
-- texts — 文本：评论 / 字幕 / 描述 / 标题
-- ⭐ 挖掘「更多数据」金矿：评论区可挖用户 JTBD 等定性信号，
--    不止存 comment_count(数量)，此表落地评论/字幕等文本内容。
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS texts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    platform     TEXT NOT NULL,
    scope        TEXT NOT NULL,        -- entity / item
    ref_id       TEXT NOT NULL,
    text_type    TEXT NOT NULL,        -- comment / transcript / description / title
    author       TEXT,                 -- 评论作者 (建议匿名化哈希，遵守隐私)
    content      TEXT,
    lang         TEXT,
    extra_json   TEXT,                 -- 点赞数 / 时间戳 / 回复层级 / 时间码
    captured_at  TEXT
);


-- ──────────────────────────────────────────────
-- features — 特征：AI 分析结果
-- ⭐ 支撑「更多角度」：缩略图视觉 / 评论 NLP / 字幕主题 等结构化分析落这里。
--    原 thumb_features 表的通用化 (feature_set='thumbnail_vision')。
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS features (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    platform     TEXT NOT NULL,
    scope        TEXT NOT NULL,
    ref_id       TEXT NOT NULL,
    feature_set  TEXT NOT NULL,        -- thumbnail_vision / comment_nlp / transcript_topic …
    feature_json TEXT,                 -- 结构化分析结果 (JSON)
    source       TEXT,                 -- 产出方 (gpt-vision / gemini / 本地脚本)
    analyzed_at  TEXT
);


-- ──────────────────────────────────────────────
-- 索引：按最常见的"查某实体/条目的指标/文本/特征"访问模式建
-- ──────────────────────────────────────────────
CREATE INDEX IF NOT EXISTS idx_items_entity   ON items(platform, entity_id);
CREATE INDEX IF NOT EXISTS idx_metrics_ref    ON metrics(platform, scope, ref_id, metric_name);
CREATE INDEX IF NOT EXISTS idx_texts_ref      ON texts(platform, scope, ref_id, text_type);
CREATE INDEX IF NOT EXISTS idx_features_ref   ON features(platform, scope, ref_id, feature_set);
CREATE INDEX IF NOT EXISTS idx_entities_seg   ON entities(platform, segment, category);
CREATE INDEX IF NOT EXISTS idx_items_seg      ON items(platform, segment, category);
