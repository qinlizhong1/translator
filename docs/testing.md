# 测试指南

```bash
uv run pytest                  # 全量(默认排除 live;UI 测试 offscreen)
uv run pytest -m live          # 真实 API(需 Key,不伪造)
uv run pytest tests/unit       # 单元
uv run pytest tests/integration tests/acceptance
uv run pytest tests/unit/ui -k editor
```

- 结构:tests/{unit,integration,acceptance,live} + fixtures/sample_article.md(覆盖需求 19.1 全部 17 类元素)。
- UI:QT_QPA_PLATFORM=offscreen + pytest-qt;AsyncBridge 真线程;页面逻辑经 FakeService/bridge=None 同步路径。
- HTTP:respx(mock 提供 trust_env=False http_client)或 httpx.MockTransport;**同一 Database 禁止混用 asyncio.run 与 bridge 循环**(aiosqlite 绑定创建循环,混用死锁)。
- 关键回归:fixture 端到端结构验收、30k 词长文、断点续传 4 场景(19.3)、质量三件套、SSRF 清单。
