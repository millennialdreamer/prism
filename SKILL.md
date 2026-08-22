---
name: prism
description: 平台无关的内容调研框架 — 抓小红书/B站内容，落通用五表，算收藏率/分布/集中度/爆文预测。当用户要"调研内容赛道/竞品/选题"、"分析小红书或B站数据"、"找爆款规律"、"收藏率分析"、"博主/UP主对比"时使用。
user-invocable: true
argument-hint: <平台(xhs/bilibili) / 调研主题 / 博主>
allowed-tools: Bash, Read, Write, Edit
---

# Prism · 内容调研框架

平台无关的内容调研框架，项目在 `~/projects/prism`（已 `pip install -e .`，`prism` 命令可用）。
核心信号 = **收藏率**（collect/like）：点赞测爽感，收藏测真实用价值（菜谱/教程类收藏 > 赞）。

## 最快上手（30 秒）

```bash
cd ~/projects/prism
prism demo                            # 离线脱敏数据，秒出四维分析(收藏率/图文vs视频/分布/集中度)
prism analyze bilibili --limit 15     # B站零登录真抓 + 分析
prism analyze xhs --profile Default   # 小红书(用本机已登录的 Chrome cookie 自动读，零手动)
```

## 一键 API（嵌进自己的脚本）

```python
import prism
ins = prism.analyze("bilibili", limit=15)      # B站零登录; 或 analyze("xhs", chrome_profile="Default")
ins.collect_rate_ranking(top=5)                # 收藏率排行(核心信号)
ins.note_type_compare()                        # 图文 vs 视频
ins.distribution("collect_count")              # 分位数分布
ins.concentration("view_count")                # 集中度 HHI + 头腰尾分层
```

## 架构（换平台只写一个 adapter）

- **通用五表**: entities(博主) / items(笔记·视频) / metrics(指标长表·支持时序) / texts(评论) / features(AI分析)
- **adapter 抽象**: 平台数据 → 五表契约；解析层纯函数 + 抓取层。加平台见 `framework/adapters/` + `CONTRIBUTING.md`
- **四维分析 lens**: quant(定量·集中度) / sentiment(情感·走本地 LLM) / timeseries(时序) / forecast(爆文预测)
- **合规底座**: `compliance.scrub_user` 自动脱敏(加盐哈希 ID + 丢敏感字段) + `RateLimiter` 慢速率防封

## 平台差异（已落地）

| 平台 | 登录 | 核心信号 | 备注 |
|------|------|---------|------|
| 小红书 xhs | 要 Chrome 登录态(如 Default profile，cookie 自动读) | 收藏率 collect/like | feed 列表只给赞，收藏须进详情页 |
| B站 bilibili | **零登录零签名**，公开 API 直拿 | 收藏率 + **投币率**(独有) + 弹幕 | 最快上手 |
| 抖音 douyin | **零登录**(App feed 游客接口) | 点赞/评论/收藏/分享 | 不做搜索(游客态被软墙)，走 feed 翻页 + 关键词筛选 |
| 快手 kuaishou | **零登录** | 点赞/评论/播放 | 支持按视频 ID 定向抓取 |

## 合规铁律（自动，但要知道）

- 数据脱敏：入库前自动哈希用户 ID、丢手机/IP/昵称等敏感字段
- 速率限制：慢速率 + 每日上限，防账号被封；撞上限抛 `RateLimitError`
- **仅供学习研究**，见 `DISCLAIMER.md`

## 配置（平台改版时）

字段映射全在 `framework/config/{xhs,bilibili,douyin,kuaishou}_selectors.yml` —— 平台改版只改 yml，不动代码。

详见 `~/projects/prism/README.md`（英文）/ `README_zh.md`（中文）。
