# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

TechArticleTranslator — 本地运行的 AI 英文技术文章翻译工作台(Python 3.12 / PySide6 / asyncio / SQLite)。英文 Markdown/HTML/URL → 分段调用云端 LLM → 中文 Markdown,结构保真。**`需求.txt`(仓库根)是具有约束力的规格说明**;`docs/superpowers/plans/` 是各阶段实施计划,与其冲突时以规格为准。

## Commands

```bash
uv sync --dev                                # 安装(依赖由 uv 管理)
uv run pytest                                # 全量测试(430+,live 默认剔除)
uv run pytest tests/unit/ui/test_editor_page.py -v          # 单文件
uv run pytest tests/unit/ui/test_editor_page.py::TestX::test_y -v  # 单测试
uv run pytest -m live                        # 真实 API 测试(需 TAT_*_API_KEY,不伪造)
uv run tech-article-translator gui           # 桌面界面
uv run python -m tech_article_translator translate a.md -o out --mock
uv run python -m tech_article_translator check a.md         # 质量检查(退出码 0/1/2)
```

注意:管道会吞 pytest 退出码 —— 用 `set -o pipefail && uv run pytest ... | tail`。

## 架构(跨文件才看得清的部分)

**结构保真模型(核心不变量)**:`parsers/markdown_parser.py` 用 markdown-it 产出带**行号区间**的节点树(顶层节点区间互斥覆盖全文)。受保护内容(代码/公式/Mermaid/HTML/frontmatter)的最终输出 = 原始字节,永不重新序列化;`translation/reassembler.py` 按行号区间整块替换。翻译单元是 **segment**(段落 1 个 / 表格逐格 / 超长段落按句切分),`translation/chunker.py` 生成并把行内敏感元素换成 `⟦Pn⟧` 占位符(placeholder_map 随 chunk 存储);`translation/engine` 拿到模型 JSON 后经 `inline_protector.restore` 校验占位符(损坏即重试、耗尽即失败并回滚半成品),再用 `table_codec`/`block_codec` 写回节点。

**分层**:`core → models → parsers → translation → providers/tasks/storage/export → ui`。翻译代码不得 import 具体 Provider(用 `providers/factory.build_provider(name)`);UI 页面只经 `ui/services/app_service.py` 门面 + `ui/workers/async_bridge.py`。

**润色双模式**:逐段(`polishing_engine.py`,每节点独立调用,1:1 结构锁定)与全文深度(`fulltext_engine.py` + `fulltext_batcher.py` + `fulltext_guard.py`,H1/H2 边界+token 预算切批,整批一次调用自由重写;受保护节点换 `⟦Bn⟧` 块占位符字节透传,行内敏感元素走 InlineProtector 全局重编号;**事后校验**占位符/标题层级序列/章级长度比 0.5–2.0/数字单位,失败带反馈重试一次、再失败回退逐段;difflib 相似度嫁接回节点——节点数恒定,被合并段落 `translated_content=""`,续传判定/持久化/导出 integrity 均以 `is not None` 区分空串与未译)。含 `is_manually_edited` 活节点的批整体跳过。

**线程/事件循环不变量(违者死锁)**:aiosqlite 连接绑定创建它的事件循环。桌面端所有异步操作走 AsyncBridge 的**单一后台事件循环**(QThread),Qt 信号回 UI 线程;绝不可对同一个 Database 混用 `asyncio.run(...)` 与 bridge 调用。CLI 各命令内部只用一个 `asyncio.run`。

**持久化**:`storage/` 仓储模式;`document_nodes`/`translation_chunks` 主键是 **(article_id, id)** —— node_id(n0001)只在文章内唯一,任何按 id 的 UPDATE 都必须带 article_id(v002 迁移的教训)。迁移走 `PRAGMA user_version`(`storage/migrations/vNNN_*.py`)。`tasks/task_manager.py` 经引擎 `on_chunk_done` 回调**逐 chunk 即时落盘**,任务计数每次以 SQL SUM 从库重算(跨续传才正确);恢复用 `tasks/checkpoint_manager.py`(孤儿 PROCESSING 重置、source_hash 不符强制重跑)。

**重试策略**集中在 `tasks/retry_manager.RetryPolicy`(AUTH/CONTEXT_OVERFLOW→中止;RATE_LIMIT 用 Retry-After;OUTPUT_TRUNCATED 二次即失败);引擎不再内联写阶梯。Provider `__init__` **不因缺 Key 抛错**(占位 "not-configured"),友好的缺 Key 提示归 factory。

## 硬性约定

- `translation/prompt_manager.py` 的 `TRANSLATION_RULES`(15 条)逐字来自规格 9.3,**不得改动**。
- Mock Provider 输出必须带【MOCK】前缀,不得冒充真实翻译;live 测试统一 `@pytest.mark.live`,默认剔除。
- 人工修改节点(`is_manually_edited`)永不被引擎/重译/语义检查覆盖 —— 语义检查器只有建议接口,不得提供任何写回方法。
- API Key:环境变量 `TAT_{NAME}_API_KEY` → macOS 钥匙串(`core/secrets.py`);不落库、不入日志、不进 settings(settings 白名单拦截 key/secret/token 键)。
- 用户可见文案中文;代码标识符/日志/commit message 英文;commit 用 conventional commits。
- 运行数据全在 `data/`(git 忽略);`.env` 已忽略且 CLI 会加载(已有环境变量优先)。

## 测试环境要点

- UI 测试:`QT_QPA_PLATFORM=offscreen` + pytest-qt;页面逻辑测试用 FakeService + `bridge=None` 同步路径。
- HTTP 模拟:respx **须**注入 `http_client=httpx.AsyncClient(trust_env=False)` —— 本机系统代理(127.0.0.1:7897)会让请求绕过 respx;个别场景 respx 在全量套件下拦截不稳,直接用 `httpx.MockTransport(handler)`。
- fixture:`tests/fixtures/sample_article.md` 覆盖规格 19.1 全部 17 类元素,是结构保真断言的基准。
- 流程改动后必跑的回归:fixture 端到端(`tests/integration/test_engine_fixture.py`)、断点续传 4 场景(`tests/integration/test_resume_e2e.py`)、30k 词长文(`tests/acceptance/test_cli_e2e.py`)。
