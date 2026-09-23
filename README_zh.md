# Prism · 棱镜

<p align="center">
  <img src="docs/assets/social-preview.png" alt="Prism — the analysis layer for social content. Ranks by save-rate, not likes." width="840">
</p>


> 🇬🇧 English: [README.md](./README.md)

**平台无关的内容调研框架** — 一束内容数据射入，多维洞察透出（定量 / [判断](#用评分卡判断内容) / 情感 / 时序 / 预测）。

**已支持四个平台**：小红书 / B站 / 抖音 / 快手。同一套通用五表 + 五维分析，换平台只写一个新 adapter。核心信号是**收藏率**（非点赞），配置化抗改版，合规脱敏。

### Prism 的位置

开源世界已经有很成熟的**采集器**，真正缺的是采集器*之上*那一层 —— 把原始抓取变成结构化、可对比、可导出的洞察。Prism 就是这层分析层。

- **面向**：想*自己掌控*数据、而非租用黑盒面板的技术型运营、独立开发者、中小数据团队。
- **数据自带**：Prism 讲一套通用五表，喂它内置 adapter、[MediaCrawler](https://github.com/NanmiCoder/MediaCrawler) 导出或任意来源都行（见下方「自带数据」）。
- **为什么不用 SaaS**：商业工具闭源、按平台割裂、按品牌定价；Prism 开源、*一套*统一口径跨平台、可完全私有化部署。

---

## ✨ 特性

- 🕵️ **抓取**：复用 cookies + 解析帖子页 `window.__INITIAL_STATE__`，无需第三方 API
- 🗄️ **通用五表 schema**：`entities`(博主) / `items`(笔记) / `metrics`(赞藏评长表) / `texts`(评论·正文) / `features`(AI 分析)，跨平台可对比
- 📊 **分析**：定量 `quant` / **判断 `judge`(评分卡 → 带概率的类型化判断)** / 情感 `sentiment`(走本地 LLM，可配置 OpenAI 兼容端点) / 时序 `timeseries` / 预测 `forecast`(线性回归回测)
- 🎯 **小红书专精**：⭐ **收藏率为核心指标**(非点赞) / 封面图分析 / 话题标签时效 / 图文 vs 视频
- ⚙️ **配置化抗改版**：字段映射外置 `framework/config/*.yml`，小红书改版**只改 yml 不改代码**
- 🛡️ **合规脱敏**：用户 ID 加盐 HMAC 哈希 + 丢敏感字段 + 速率限制防封

---

## 📦 安装

```bash
git clone https://github.com/millennialdreamer/prism.git
cd prism
pip install -e ".[forecast]"        # forecast 可选(装 scikit-learn)
```

### 配置 cookies（两种方式）

**方式 A — macOS 自动读 Chrome（推荐，零手动操作）**

本机已用 Chrome 登录小红书 → 直接从 Chrome profile 自动读 + 解密 cookies，无需手动导出：

```python
adapter = xhs.XHSAdapter(chrome_profile="Default")   # Default=默认profile；多 profile 见下
```

> 依赖 `pycryptodome`（装：`pip install -e ".[cookies]"`）；首次会弹一次 Keychain 授权（点「允许」）。仅 macOS。
> `python3 -m framework.adapters.xhs_cookies` 可自检各 profile 小红书登录态（只报数量，不打印明文）。

**方式 B — 手动导出 cookies.json（通用，跨平台 / CI / 非 Chrome）**

Chrome 登录小红书 → 按 `F12` 打开 Console → 运行下面这段（把 cookies 复制到剪贴板）→ 存为 `~/cookies.json`：

```javascript
copy(JSON.stringify(document.cookie.split('; ').map(c => {
  const [name, ...r] = c.split('=');
  return { name, value: r.join('='), domain: '.xiaohongshu.com', path: '/' };
})))
```

> ⚠️ `~/cookies.json` 含登录态，已被 `.gitignore` 拦截，**切勿提交**。约 30 天过期，失效后重新导出。

---

## 🚀 快速开始

### 30 秒看效果（零配置、不联网）

```bash
pip install -e ".[forecast]"
prism demo
```

约一秒后输出：

<p align="center">
  <img src="docs/assets/demo.svg" alt="prism demo 终端演示：收藏率榜单前排全是攻略类，后接内容形态、分布与集中度分析。" width="782">
</p>

<details>
<summary>同样内容的可复制文本</summary>

```
① Collect-rate ranking (save/like — Prism's core signal):
    2.38  save   1520 / like    640   Every visa document I needed, in order
    1.82  save   1655 / like    910   Reading a rental contract line by line
    1.82  save   1490 / like    820   How to pick a rice cooker without overpaying
     1.6  save   1980 / like   1240   12 museums in the city that are free on Sunda…
    1.24  save   2610 / like   2100   Beginner sourdough: the whole schedule on one…

② By content type (avg saves):
   image    n=9    avg_save=1748
   video    n=11   avg_save=693

③ Save distribution: n=20 median=940 p90=1980 max=2610
④ Save concentration: HHI=657 top3-share=0.284
```

</details>

排在收藏率前列的**全是攻略类**。同一批数据改按点赞排，出来的是猫和日落——两份完全不同的榜单。这就是 Prism 坚持按收藏率排序的理由。


```python
# 1) 纯解析(无需 cookies,可用 mock HTML 测试)
from framework.adapters.xhs import parse_initial_state, extract_note, note_to_records

note = extract_note(parse_initial_state(html))          # html = 帖子页源码
entity, item, metrics, texts = note_to_records(note)
# metrics 含 like_count / collect_count(收藏) / comment_count；entity 已脱敏(anon_id)

# 2) 真抓(需 cookies,内置慢速率防封)
from framework.adapters import xhs
adapter = xhs.XHSAdapter(chrome_profile="Default")      # macOS 自动读;或 cookies_path="~/cookies.json"

# 单篇
records = adapter.fetch_note_by_url("https://www.xiaohongshu.com/explore/<note_id>")
# 批量抓首页推荐流(feed→逐详情拿收藏); 端到端 demo 见 examples/fetch_live.py
batch = adapter.fetch_feed(limit=10)                     # [(entity, item, metrics, texts), ...]
```

---

## 自带数据

内置 adapter 只是填充 schema 的一种方式，不是唯一方式。手里已经有数据了——MediaCrawler
导出、同事发来的 CSV、自己爬虫的产出——导进来，整个分析层照样零改动跑：

```python
from framework.store import Store
from framework.importers import import_csv

store = Store("research.db")
import_csv(store, "xhs_notes.csv", platform="xhs", preset="mediacrawler_xhs")
# {'items': 1204, 'metrics': 4816, 'texts': 1180, 'entities': 87, 'skipped': 0}
```

预设内置了 MediaCrawler 的小红书和 B 站导出格式。其他格式，把列名描述一次就行：

```python
from framework.importers import import_rows, FieldMap

import_rows(store, rows, platform="my_platform", mapping=FieldMap(
    item_id="post_id", title="headline", author_id="user",
    metrics={"like_count": "likes", "collect_count": "saves"}))
```

作者 ID 入库前一样走加盐哈希——导入不是绕开脱敏的后门。

## 用评分卡判断内容

指标只告诉你一条内容**表现如何**，从不告诉你它**是什么**。`judge` 透镜补的就是这一列：
用一张 **评分卡**（YAML）声明你想要的判断，库里每条内容都会得到类型化的答案和概率，代码可以直接拿去用。

底层走 [TypeSafe 的 Jev](https://typesafe.ai) —— 一个只返回类型化判断、不生成文本的 System One 模型，
所以不存在"从一段话里把 JSON 抠出来"这种事。**API key 用你自己的**，Prism 不内置、不代理、不替谁付钱。

```bash
prism judge validate mycard.yml                  # 校验卡片 —— 离线、免费
prism judge run --card mycard.yml --dry-run      # 会问什么、大概花多少钱，一分不花
prism judge run --card mycard.yml                # 需要 TYPESAFE_API_KEY
prism judge report --card mycard.yml             # 看判断结果分布
```

卡片就是一组问题。换张卡，同一个引擎就去判商品文案、简历或客服工单：

```yaml
questions:
  domain:                      # choice —— 从固定选项里选一个，附带完整概率分布
    type: choice
    instructions: 这条帖子属于哪个内容领域？
    criteria: {穿搭: "服装搭配、买衣服", 健身: "运动、身材管理", ...}

  is_complaint:                # noul —— 某个条件成立的概率
    type: noul
    instructions: 作者是否在吐槽或表达不满？

  reference_value:             # score —— 在有序且各自描述清楚的等级上取位置
    type: score
    instructions: 这条内容有多值得日后回头查阅？
    criteria:
      - "没有可供日后查阅的具体信息"
      - "有具体信息，但缺少关键适用条件"
      - "有具体信息，并交代了关键适用条件"
```

有三条性质是刻意设计的，每一条在测试里都有对应用例钉着：

- **每一条输入都落在 `ok` / `partial` / `missing_input` / `error` 四态之一，且四种都写库。**
  覆盖率如实上报，绝不悄悄缩水。没有正文的帖子记为**缺输入**，而不是打个低分
  —— 这是两个完全不同的结论。
- **不给总分。** 卡片输出的是一组互相独立的判断，没有任何东西把它们揉成一个数。
  加权是"什么算好"的策略主张，必须拿真实结果验证过才成立；而一个总分恰好毁掉做这件事所需的
  诊断力——你再也分不清是维度选错了还是权重拍错了。要合并，请在你自己的代码里，明明白白地合。
- **数据结构里根本没有放公式的字段**，所以没有任何东西可以 `eval`。卡片是拿来互相传的，
  一张能夹带可执行文本的卡片就是一个代码执行漏洞。

录一次可以永远重放 —— 测试、演示和 CI 都不需要 key、不花一分钱：

```bash
prism judge run --card mycard.yml --record runs/v1.jsonl   # 联网跑一次
prism judge run --card mycard.yml --replay runs/v1.jsonl   # 离线、免费、结果一致
```

重放以输入内容的摘要为键，所以改了正文之后，绝不会悄悄把旧判断喂给你。

**卡片应当声明自己判不准什么，而且要带数字。** 内置的小红书卡片带一段 `known_limitations`，
会随每次运行摘要一起打印。第一条值得在这儿复述，因为它和直觉相反。

中文里有**欲扬先抑**——「太卷了」字面是抱怨，实为赞叹。拿一条这样的帖子，
**只改问题措辞、其他全不动**：

| 问题怎么问 | 正面概率 | |
| --- | --- | --- |
| 完全不提反讽 | 0.68 | 判对 |
| 「注意反讽、字面不算数」但不给例子 | **0.45** | 更差，有时判错 |
| 卡片实际用的措辞，带具体例句 | 0.95 | 判对且确定 |

**半吊子的提醒比不提醒更糟。** 让模型别信字面、却不给它看那是什么样子，
它就会对真心夸奖的内容过度怀疑。而例句是能泛化的——五个卡片里从没点名的
欲扬先抑词全部读对——所以要给就给具体的，否则不如不给。

有两条测试钉着它：`pytest -m contract` 验证卡片现有措辞仍能读对这类帖子；
`PRISM_CONTRACT_STRICT=1 pytest -m contract` 还会重新测量上面那个差距，
哪天模型改进、这段提示变成多余，过期的说明会被抓出来，而不是变成没人复查的陈年迷信。
两者都需要 key、会花掉几厘钱，所以默认套件里都不跑——改卡片时或发布前手动跑。

> 「这些判断到底能不能预测真实表现」—— 用 `metrics` 表里现成的互动数据去验证 —— 是下一步，
> 不是本版本做出的承诺。类型化输出保证的是接口，不是真相。

## 🏗️ 架构

```
prism/
├── compliance.py              # 脱敏(scrub_user / anon_id) + 速率限制(RateLimiter)
├── config/
│   └── xhs_selectors.yml      # 字段映射配置(小红书改版只改这里)
├── framework/
│   ├── adapter.py             # 数据契约 Entity/Item/Metric/Text + SourceAdapter 接口
│   ├── schema.sql             # 通用五表
│   ├── store.py               # 落库层(所有平台共用)
│   ├── adapters/xhs.py        # 小红书适配器(解析纯函数 + 抓取 + fetch_feed 批量)
│   ├── adapters/xhs_cookies.py# macOS Chrome cookie 自动读解密(便利层,可选)
│   ├── judging/               # 评分卡(card.py) + 判断来源(provider.py, 含离线 replay)
│   └── analysis/              # quant / judge / sentiment / timeseries / forecast
├── DISCLAIMER.md   LICENSE   pyproject.toml
```

- **adapter** 把平台数据翻译成统一契约 → **store** 落五表 → **analysis** 走通用表(跨平台复用)
- **收藏(collect) 与点赞并列一级指标** —— 小红书的内容价值靠"收藏"衡量，这是与 YouTube/抖音最大的不同

---

## ⚖️ 合规

仅供**学习与研究**。数据入库前脱敏（用户 ID 加盐哈希、丢手机/IP/昵称等敏感字段），内置速率限制防止账号被封。详见 **[DISCLAIMER.md](./DISCLAIMER.md)**。

## 📄 License

[MIT](./LICENSE)。
