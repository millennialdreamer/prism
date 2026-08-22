# 架构文档 (ARCHITECTURE)

## 一、数据流

```
小红书帖子页 HTML
  │
  ├─ [解析层 · 纯函数] parse_initial_state → extract_note → note_to_records
  │     ├─ 提取: 笔记ID/类型/标签/封面 + 指标(赞/收藏/评论/分享)
  │     ├─ 脱敏: compliance.scrub_user (加盐 HMAC 哈希用户ID + 丢敏感字段)
  │     └─ 产出: Entity / Item / Metric / Text 契约对象
  │
  ├─ [抓取层] XHSAdapter._fetch_html (指数退避 + cookie 失效检测) / fetch_note_by_url
  │     └─ 字段映射来自 framework/config/xhs_selectors.yml
  │
  └─ [存储层] Store.upsert_entity / upsert_item / add_metric / add_text / add_feature
        └─ 写入 SQLite 五表

  [分析层] framework/analysis/xhs_insights.py  ← 读五表
        collect_rate_ranking / note_type_compare / topic_frequency
```

## 二、五表 ER（字段对照 `framework/schema.sql`）

### entities（博主）
`platform` · `entity_id` · `entity_type`(author) · `name` · `segment` · `category` · `profile_json`(平台特定) · `status` · `captured_at`　**PK=(platform, entity_id)**

### items（笔记）
`platform` · `item_id` · `entity_id`(→entities) · `item_type`(note) · `title` · `url` · `published_at` · `segment` · `category` · `meta_json`(note_type/cover/tags) · `status` · `captured_at`　**PK=(platform, item_id)**

### metrics（长表，支持时序）
`id` · `platform` · `scope`(**entity / item**) · `ref_id` · `metric_name`(**like_count / collect_count / comment_count / share_count**) · `metric_value` · `captured_at`

### texts（评论·描述）
`id` · `platform` · `scope` · `ref_id` · `text_type`(comment / desc) · `author`(已哈希) · `content` · `lang` · `extra_json` · `captured_at`

### features（AI 分析结果）
`id` · `platform` · `scope` · `ref_id` · `feature_set` · `feature_json` · `source` · `analyzed_at`

**关系**：entities 1──N items；items 1──N metrics/texts/features；metrics 也可挂 entity（scope=entity，如博主订阅数）。

## 三、模块职责

| 文件 | 职责 | 关键类/函数 |
|------|------|-----------|
| `compliance.py` | 脱敏 + 流控 | `scrub_user` / `RateLimiter`(退避·日上限·跨天重置·线程锁) |
| `framework/adapter.py` | 数据契约 + 适配器抽象 | dataclass `Entity/Item/Metric/Text` + `SourceAdapter`(`fetch_entity`/`fetch_items`) |
| `framework/schema.sql` | 五表 DDL | entities/items/metrics/texts/features |
| `framework/store.py` | 统一落库 | `Store`(`upsert_*`/`add_*`) |
| `framework/adapters/xhs.py` | 小红书解析+抓取 | 解析纯函数 `parse_initial_state`/`extract_note`/`note_to_records` + `XHSAdapter` |
| `framework/config/*.yml` | 字段映射(抗改版) | regex / note 路径 / metrics 映射 |
| `framework/analysis/xhs_insights.py` | 五表专精分析 | `collect_rate_ranking`/`note_type_compare`/`topic_frequency` |

## 四、设计原则

- **翻译-落地-分析分离**：adapter 翻译平台数据→契约，store 统一落地，analysis 只碰通用五表（跨平台复用）。
- **解析与抓取解耦**：解析为纯函数（无网络 I/O），可 mock 单测。
- **配置化抗改版**：字段映射全在 `xhs_selectors.yml`，改版只改配置。
- **收藏率为核心信号**：小红书内容价值靠收藏衡量（区别于点赞）。
- **合规脱敏优先**：用户 ID 加盐哈希、丢敏感字段；RateLimiter 限速防封。
