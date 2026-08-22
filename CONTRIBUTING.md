# 贡献指南 (CONTRIBUTING)

感谢关注 prism！本指南帮你快速上手，尤其是**添加新平台适配器**。

## 开发环境

```bash
pip install -e ".[forecast,dev]"
pytest tests/        # 离线测试，不需 cookies/网络
```

## 加新平台 adapter（核心扩展点）

1. 在 `framework/adapters/` 新建文件（如 `douyin.py`），继承 `framework/adapter.py` 的 `SourceAdapter`，实现两个方法：
   - `fetch_entity(seed: dict) -> tuple[Entity, list[Metric]]` —— 拉账号 profile + 指标
   - `fetch_items(entity_id: str, limit=20) -> Iterator[tuple[Item, list[Metric]]]` —— 拉内容 + 指标
2. **字段映射写进 `framework/config/*.yml`，别硬编码** —— `framework/adapters/xhs.py` + `config/xhs_selectors.yml` 是范例
3. **用户数据必须过 `compliance.scrub_user` 脱敏**（加盐哈希 ID + 丢敏感字段）
4. 参考 xhs.py 的**分层**：
   - **解析层（纯函数）**：原始数据 → 契约对象，无网络 I/O，易 mock 单测
   - **抓取层**：网络请求 + 指数退避 + cookie 失效检测 + 速率限制

## 代码规范

- 完整类型注解
- **写判分离**：自己写的代码请他人或另一模型 review，不自审自合
- **绝不提交** `cookies.json` / `.env` / 真实数据库（`.gitignore` 已拦）；本地调试用 `examples/make_demo.py` 的脱敏 demo

## 提 PR 前检查清单

- [ ] `pytest tests/` 全部通过
- [ ] 新平台配了 `framework/config/*.yml` 字段映射文件
- [ ] 所有用户数据输出经过 `compliance.scrub_user`
- [ ] 未夹带 cookies / .env / 真实数据
- [ ] 代码经过至少一次 review（写判分离）
