# Changelog

本项目遵循[语义化版本](https://semver.org/lang/zh-CN/)。

## [0.3.0] - 2026-08-22

**平台覆盖翻倍**：新增抖音 / 快手 adapter（共四平台）+ 定位锐化为「分析层」+ 合规边界明确化。

### 新增
- **抖音 adapter**（`framework/adapters/douyin.py`）：走 App 端 feed 游客接口，零登录零扫码；支持赛道关键词过滤
- **快手 adapter**（`framework/adapters/kuaishou.py`）
- 两平台各自的字段映射配置 `config/{douyin,kuaishou}_selectors.yml`
- **可扩展性铁证再次成立**：为小红书写的分析层（`collect_rate_ranking` 等）零改动跑在全部四个平台

### 变更
- **定位锐化**：从「内容调研框架」明确为 **采集器之上的分析层**（中英 README 同步）；数据可来自内置 adapter，也可来自任意外部导出
- ROADMAP 全面重写（此前列为「待实现」的多数项其实已交付）
- DISCLAIMER 升级：明确**禁止商用**、覆盖四平台、新增**技术边界声明**与法律参考

### 移除
- **移除抖音 a_bogus 签名相关代码**（含 CLI `--sign` 参数）。Prism 明确不实现、不分发任何反爬签名绕过手段。
  该功能原本即默认关闭，且游客接口实测无需签名，移除后 adapter 功能不受影响。

### 修复
- 文档与代码一致性：METHODOLOGY 中尚未实现的分析维度（封面图 / 投流识别）明确标注为 Roadmap

## [0.2.0] - 2026-06-15

**项目更名 Prism**（平台无关内容调研框架，小红书首发 adapter；原 xhs-research-skill）+ 端到端真数据跑通 + cookie 自动化 + 经写判分离二次 review 加固。

### 新增
- **cookie 自动读解密**（`framework/adapters/xhs_cookies.py`）：macOS 从 Chrome profile 自动读+解密 cookies，零手动导出（便利层，没有则回退 cookies.json）
- **批量抓取** `XHSAdapter.fetch_feed`：首页推荐流 → 逐详情拿收藏（feed 列表仅含点赞，收藏数须进详情页）
- **端到端 demo** `examples/fetch_live.py`：本机 Chrome cookies 自动读 → 抓取 → 五表 → 专精分析
- 3 个防回归测试（cookie 空密文 / fetch_feed 致命异常传播 / 单条失败跳过），共 11 测试全绿

### 修复（经写判分离二次 review 审出）
- `_decrypt` 空密文（仅 'v10' 前缀）触发 IndexError
- `tempfile.mktemp` 竞态(TOCTOU) → 改 `mkstemp` + try-finally 显式清理连接/临时文件
- `fetch_feed` 的 `except Exception` 会吞掉 RateLimiter 致命异常 → RuntimeError 重抛（避免撞限静默返回残缺数据）

### 验证
- 字段映射实测全对：likedCount / collectedCount / commentCount / shareCount
- 真实数据端到端跑通：收藏率排行 / 图文 vs 视频 / 话题高频（样本从略）

## [0.1.0] - 2026-06-15

首个版本：可上 GitHub 的小红书内容调研框架骨架（不依赖 cookies 的层 100% 完成）。

### 新增
- **通用五表 schema**（entities / items / metrics / texts / features），跨平台可对比
- **XHS adapter**（`framework/adapters/xhs.py`）：cookies + `__INITIAL_STATE__` 解析；解析层纯函数 + 抓取层（指数退避 + cookie 失效检测）
- **合规底座**（`compliance.py`）：用户脱敏（加盐 HMAC + 丢敏感字段）+ 速率限制（防封）
- **配置化**（`config/xhs_selectors.yml`）：字段映射外置，小红书改版只改 yml
- **专精分析**（`framework/analysis/xhs_insights.py`）：收藏率排行 / 图文 vs 视频 / 话题频率
- **文档**：README / SKILL.md / METHODOLOGY / ARCHITECTURE / CONTRIBUTING / DISCLAIMER
- **工程**：pyproject / LICENSE(MIT) / .gitignore / 脱敏 demo.db / 8 离线测试 / GitHub Actions CI

### 待发布（需真实 cookies）
- 实测批量抓取（搜索 / 博主页 go/no-go）、真数据洞察、爆文预测、完整终审
