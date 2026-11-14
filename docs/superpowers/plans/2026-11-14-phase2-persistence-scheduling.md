# TechArticleTranslator Phase 2 实施计划(SQLite 持久化 + 任务调度 + 断点续传)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 翻译过程全量持久化到 SQLite(需求 14 的 7 张表 + 版本迁移),实现逐 chunk 即时落盘、程序重启后断点续传(不重复调用已完成 chunk)、重试策略集中化与请求限速、macOS Keychain 存 API Key、本地图片复制到导出目录;CLI 增加 `tasks`/`config` 命令与 `--resume`。

**Architecture:** 新增 `storage/`(aiosqlite + 仓储模式 + PRAGMA user_version 迁移)与 `tasks/`(TaskManager 编排、CheckpointManager 恢复、RetryPolicy 策略、RateLimiter 限速)。引擎重构为"每 chunk 结束回调"模式,TaskManager 在回调里即时写库;恢复时从库中重建 ParsedDocument 与已存 chunks,跳过已完成分段直接续传。UI 无涉(Phase 3)。

**Tech Stack:** 新增依赖 aiosqlite、keyring;其余沿用 Phase 1。

**Spec:** `/Users/doushabao/selftools/translator/需求.txt`(重点:十、十四、十八、19.3)

**Phase 1 现状接口(本计划消费):** `MarkdownParser.parse`、`TranslationEngine.translate_document(doc, analysis, article_id)`、`Chunker.build_chunks`、`TranslationChunk.placeholder_map/segments`、`ProviderError.kind/retry_after`、`MarkdownExporter.export`、`AppSettings.data_dir`。

## Global Constraints(继承 Phase 1,新增部分加粗)

- 每完成一个 Chunk **立即写入 SQLite,不得攒批**(需求 10.3)。
- **不重复翻译已完成且未变化的 Chunk**:恢复时按 chunk 状态 + source_text 哈希判断。
- 数据库必须支持**版本迁移**(PRAGMA user_version + 顺序 SQL,禁止破坏性变更无迁移)。
- **API Key 优先 macOS Keychain(keyring),不得明文入库/入日志/入 app_settings**。
- 恢复时**孤儿 PROCESSING 状态重置为 PENDING**(需求 10.3 第 4 条)。
- 日志必须含 task_id/chunk_id/模型名/错误类型/重试次数/耗时(需求 十八);禁止记录 Key 与完整敏感请求头。
- 本地图片**复制到输出目录并保留相对路径**,重名自动改名,失败记录不静默(需求 11.2/11.3)。
- 取消/暂停不删除已有翻译结果(需求 10.5)。
- 新增测试全部 TDD;`set -o pipefail` 贯穿;live 测试默认跳过。
- 数据库文件固定 `data/database/tat.sqlite3`(git 已忽略 data/)。

## Review Focus(本阶段最易咬人的五类,均已钉死测试)

1. **恢复后 chunk 边界漂移**:重跑时若重新分段,chunk_id 与库中错位 → 恢复必须加载已存 chunks 而非重新 chunk(Task 8 roundtrip 测试断言 chunk_id/segments 逐一相等)。
2. **写库与内存状态不一致**(崩溃在"模型返回后、落盘前")→ TaskManager 在同一协程内先写 chunk 行再更新 task 行;SQLite 写失败时任务标记 FAILED 并抛错,不静默(Task 9)。
3. **content_hash 误判**:原文未变但代码重跑应跳过;原文变了应失效 → 用 chunk.source_text 的 sha256 与库中比对,不等则该 chunk 重置 PENDING(Task 8)。
4. **Keyring 不可用环境**(Linux CI/无钥匙串)→ secrets 层捕获 keyring 异常回退"仅环境变量"并记录,不崩溃(Task 10)。
5. **图片路径解析基准错误**:原文 `images/a.png` 相对**源文件目录**而非 CWD → ImageManager 以 source_path 父目录解析(Task 11)。

---

# 任务分解

### Task 1: 依赖 + 数据库骨架 + 迁移框架(v1 七张表)

**Files:**
- Create: `src/tech_article_translator/storage/__init__.py`、`storage/database.py`、`storage/migrations/__init__.py`、`storage/migrations/v001_initial.py`
- Test: `tests/unit/storage/test_database.py`

**Interfaces:**
- `class Database:`  - `__init__(self, db_path: Path)`;`async def connect()`;`async def close()`;`async def migrate() -> int`(返回应用后的版本号)
  - `async def execute(sql, params=()) -> sqlite3.Cursor`;`async def fetch_one(sql, params=()) -> dict | None`;`async def fetch_all(...) -> list[dict]`;内部单写连接 + `asyncio.Lock`(aiosqlite)
- `v001_initial.py`:`MIGRATION_SQL` 常量,建需求 14.1-14.7 七张表:
  - `articles`(id TEXT PK, title, source_type, source_path, source_url, original_content, original_content_hash, language, created_at, updated_at, status)
  - `document_nodes`(id TEXT PK, article_id FK, parent_id, node_type, sequence INT, chapter_id, original_content, translated_content, content_hash, is_translatable INT, translation_status, is_manually_edited INT, meta_json, created_at, updated_at)
  - `translation_chunks`(id TEXT PK, article_id, chapter_id, sequence INT, source_node_ids_json, source_text, source_hash, context_summary, terminology_snapshot_json, segments_json, placeholder_map_json, estimated_tokens, translated_result_json, status, retry_count INT, error_message, created_at, updated_at)
  - `terminology`(id TEXT PK, source_term, target_term, scope, domain, description, priority INT, enabled INT, created_at, updated_at, UNIQUE(source_term, scope, domain))
  - `translation_tasks`(id TEXT PK, article_id, provider, model, status, total_chunks INT, completed_chunks INT, failed_chunks INT, progress REAL, started_at, completed_at, error_message, created_at, updated_at)
  - `translation_history`(id INTEGER PK AUTOINCREMENT, node_id, old_translation, new_translation, source, created_at)
  - `app_settings`(key TEXT PK, value_json)
  - 索引:`document_nodes(article_id)`、`translation_chunks(article_id, sequence)`、`translation_tasks(article_id)`
- 迁移机制:`PRAGMA user_version` 当前版本;`migrations/` 内按序号模块导出 `VERSION: int` 与 `MIGRATION_SQL`;`migrate()` 跳过已应用版本,事务内执行 SQL + 更新 user_version。

- [ ] Step 1: `uv add aiosqlite keyring`,失败测试:空库 `migrate()` 后 user_version==1;七张表存在(`sqlite_master` 查询);重复 `migrate()` 幂等(user_version 仍 1,不抛错);`fetch_one/fetch_all/execute` 基本读写。
- [ ] Step 2: RED → 实现 Database + v001 → GREEN。
- [ ] Step 3: commit `feat: sqlite storage skeleton with migration framework`。

### Task 2: articles + document_nodes 仓储

**Files:**
- Create: `storage/repositories/__init__.py`、`storage/repositories/article_repo.py`、`storage/repositories/node_repo.py`
- Test: `tests/unit/storage/test_article_node_repo.py`

**Interfaces:**
- `class ArticleRepository(db: Database)`:`upsert(article: Article) -> None`、`get(article_id) -> Article | None`、`find_by_hash(content_hash) -> Article | None`、`update_status(article_id, status)`。
- `class DocumentNodeRepository(db)`:`replace_for_article(article_id, nodes: list[DocumentNode]) -> None`(事务内删旧插新,meta 序列化)、`load_for_article(article_id) -> list[DocumentNode]`、`update_translation(node_id, translated_content, status, is_manually_edited=None) -> None`、`update_many_translation(pairs: list[...]) -> None`(单事务批量,断点续传回调用)。
- `ParsedDocument` 重建辅助:`load_document(article_id) -> ParsedDocument | None`(从 articles.original_content 重新 parse + 用库中节点状态覆盖:translation_status/translated_content/is_manually_edited;节点结构与 parse 结果按 node_id 对齐,缺失节点记日志并保持 parse 结果)。

- [ ] Step 1: 失败测试:Article upsert→get roundtrip(含 None 字段);find_by_hash 命中;node replace→load roundtrip(meta dict 含 rel_lines/grid 深层结构);update_many_translation 批量生效;load_document 用 fixture 真实 parse 后覆盖某节点 translated_content 后取回状态正确。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: article and node repositories`。

### Task 3: chunks + terminology 仓储

**Files:**
- Create: `storage/repositories/chunk_repo.py`、`storage/repositories/terminology_repo.py`
- Test: `tests/unit/storage/test_chunk_terminology_repo.py`

**Interfaces:**
- `class ChunkRepository(db)`:`replace_for_article(article_id, chunks)`、`load_for_article(article_id) -> list[TranslationChunk]`(按 sequence 排序;segments/terminology_snapshot/placeholder_map/translated_result 反序列化)、`update_chunk(chunk: TranslationChunk) -> None`(状态/translated_result/retry_count/error_message/context_summary/source_hash)、`reset_stale_processing(article_id) -> int`(PROCESSING→PENDING,返回数量,断点续传第 4 条)。
- `class TerminologyRepository(db)`:`upsert(entries)`(UNIQUE 冲突时 ON CONFLICT DO UPDATE)、`list_entries(scope=None, enabled=None)`、`delete(entry_id)`、`replace_scope(article_id 无关的 scope 批量)`;与内存 `TerminologyManager` 互转:`to_manager() -> TerminologyManager`、`from_manager(mgr)`。

- [ ] Step 1: 失败测试:chunk roundtrip(含 placeholder_map 嵌套 dict、segments 列表、translated_result);update_chunk 只改指定字段;reset_stale_processing 仅重置 PROCESSING;terminology upsert 冲突更新而非报错;to_manager 后 select_for_text 可用;CSV→repo roundtrip。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: chunk and terminology repositories`。

### Task 4: tasks + history + settings 仓储

**Files:**
- Create: `storage/repositories/task_repo.py`、`storage/repositories/history_repo.py`、`storage/repositories/settings_repo.py`
- Test: `tests/unit/storage/test_task_history_settings_repo.py`

**Interfaces:**
- `class TaskRepository(db)`:`create(task: TranslationTaskRecord)`、`update(task)`、`get(task_id)`、`list_recent(limit=20)`、`list_by_status(status)`。
- `@dataclass TranslationTaskRecord`(models/task.py 新建):id/article_id/provider/model/status: TaskStatus 枚举(created/analyzing/ready/translating/paused/checking/completed/failed/cancelled,需求 10.2)/total_chunks/completed_chunks/failed_chunks/progress/started_at/completed_at/error_message/timestamps。
- `class HistoryRepository(db)`:`record(node_id, old_translation, new_translation, source: str)`、`list_for_node(node_id)`。
- `class SettingsRepository(db)`:`get(key, default=None)`、`set(key, value)`(value_json);禁止写入包含 `api_key`/`secret` 字样的键(`ValueError`)。

- [ ] Step 1: 失败测试:task create→update→list_recent;progress 计算由调用方传入;history record/list 顺序;settings roundtrip + 拒绝 `api_key` 键。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: task history settings repositories`。

### Task 5: 引擎重构——chunk 回调 + 存量 chunk 执行入口

**Files:**
- Modify: `translation/translation_engine.py`
- Test: `tests/unit/translation/test_engine_callback.py`

**Interfaces:**
- `translate_document(doc, analysis, article_id, on_chunk_done=None)`:内部分块后调 `translate_existing_chunks`;`on_chunk_done: Callable[[TranslationChunk, ChunkOutcome], Awaitable[None]] | None`,每个 chunk 终态(COMPLETED/FAILED)后 await;回调抛错 → 视为致命,中止文档(aborted_reason="callback_error"),已完成结果保留。
- `translate_existing_chunks(doc, chunks, analysis, previous_context_seed="", on_chunk_done=None) -> EngineResult`:恢复路径入口,不重新分段;previous_context_seed 用于恢复时接续上文。
- 既有公开行为与全部既有测试不变(行为保持重构)。
- **Why 回调而非引擎直写库**:引擎不依赖 storage(保持模块边界,需求 原则五)。

- [ ] Step 1: 失败测试:回调收到每个 chunk 的终态与 outcome(顺序、completed 数);回调抛错 → aborted_reason=="callback_error" 且已完成 chunk 的节点译文保留;`translate_existing_chunks` 用预建 chunks 执行且不再调 Chunker(monkeypatch Chunker.build_chunks 断言未调用)。
- [ ] Step 2: RED → 重构(小步,既有 187 测试保持绿)→ GREEN;commit `refactor: engine chunk callback and stored-chunk entrypoint`。

### Task 6: RetryPolicy 集中 + RateLimiter

**Files:**
- Create: `tasks/retry_manager.py`、`tasks/scheduler.py`
- Modify: `translation/translation_engine.py`(内联策略改调 RetryPolicy)
- Test: `tests/unit/tasks/test_retry_scheduler.py`

**Interfaces:**
- `@dataclass RetryDecision: action: Literal["retry","abort","fail"], sleep_seconds: float, reason: str`
- `class RetryPolicy(max_attempts, backoff_base)`:`decide(error: ProviderError | None, attempt: int, issues: list[str]) -> RetryDecision`:AUTH/CONTEXT_OVERFLOW→abort;RATE_LIMIT→retry(sleep=retry_after or backoff);NETWORK/TIMEOUT/INVALID_RESPONSE/parse 失败→retry 指数退避;OUTPUT_TRUNCATED 第 2 次起→fail;attempt≥max_attempts→fail。
- `class RateLimiter(min_interval: float = 0.0)`:`async def acquire()`(上次请求后不足 interval 则 sleep;单调时钟)。引擎在每次 provider 调用前 `await rate_limiter.acquire()`;`TranslationEngine(..., rate_limiter=None)` 可注入。
- 行为等价性:既有引擎重试测试(rate_limit sleep 9.0 / auth abort / 垃圾 JSON fail)全部保持绿。

- [ ] Step 1: 失败测试:RetryPolicy 各错误类别决策表(含 OUTPUT_TRUNCATED 首试 retry、二试 fail;attempt 耗尽 fail);RateLimiter 间隔(monkeypatch asyncio.sleep 记录,两次 acquire 第二次 sleep≥interval-ε)。
- [ ] Step 2: RED → 实现 → 引擎接入 → 全量绿;commit `feat: centralized retry policy and rate limiter`。

### Task 7: secrets 层(Keychain 优先,环境变量回退)

**Files:**
- Create: `core/secrets.py`
- Test: `tests/unit/core/test_secrets.py`

**Interfaces:**
- `SERVICE = "tech_article_translator"`;`store_api_key(provider: str, key: str) -> None`;`get_api_key(provider: str) -> str | None`(顺序:环境变量 `TAT_{PROVIDER}_API_KEY` → keyring);`delete_api_key(provider)`;keyring 任何异常(无后端/用户拒绝)→ 捕获记 warning 返回 None,不崩溃。
- CLI 集成放 Task 11。

- [ ] Step 1: 失败测试:monkeypatch keyring.set_password/get_password 内存实现 → 存取 roundtrip;get 优先环境变量;keyring 抛 PasswordSetError → store 不抛;get 时 keyring 抛 → 返回 None 且有 warning 日志。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: keychain-backed secrets with env fallback`。

### Task 8: CheckpointManager(状态重建与跳过判定)

**Files:**
- Create: `tasks/checkpoint_manager.py`
- Test: `tests/unit/tasks/test_checkpoint_manager.py`

**Interfaces:**
- `class CheckpointManager(db, parser: MarkdownParser)`:
  - `async def load(article_id) -> Checkpoint | None`;`@dataclass Checkpoint: article, doc, chunks, task, analysis`
  - 重建:`load_document`(Task 2)+ `chunk_repo.load_for_article` + task 行;`analysis` 存于 articles 表新列?→ 存 `app_settings` 键 `analysis:{article_id}`(JSON,ArticleAnalysis 序列化),避免改表。
  - `async def plan_resume(checkpoint) -> ResumePlan`;`@dataclass ResumePlan: runnable_chunks(状态 PENDING/FAILED 且 source_hash 与库一致→直接跑;hash 不一致→标 stale 重跑), skipped_completed(数量), stale_processing_reset(数量)`;`source_hash = sha256(chunk.source_text)`。
  - `async def save_analysis(article_id, analysis)`。
- 依赖注入 db 与 repos,自身无业务重试。

- [ ] Step 1: 失败测试(内存 sqlite):完整持久化(fixtured doc+chunks+task+analysis)→ load 后:chunks 的 chunk_id/sequence/segments/placeholder_map 与保存值逐一相等(防边界漂移);plan_resume:全 COMPLETED→runnable 空;两个 COMPLETED 一个 FAILED→runnable 仅后者;手工把某 chunk source_text 改库后 hash 不符→该 chunk 进 runnable 且标记 stale;PROCESSING 孤儿→reset 计数 1 且进 runnable;analysis roundtrip。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: checkpoint manager with hash-based resume planning`。

### Task 9: TaskManager(创建/运行/逐 chunk 落盘/取消)

**Files:**
- Create: `tasks/task_manager.py`
- Test: `tests/unit/tasks/test_task_manager.py`

**Interfaces:**
- `class TranslationTaskManager(provider_factory: Callable[[str], BaseLLMProvider], db, terminology_manager, settings_repo)`:
  - `async def start(article: Article, doc: ParsedDocument, analysis: ArticleAnalysis | None = None, task_id: str | None = None) -> EngineResult`:建 task 行(created→analyzing);若无 analysis 先 analyzer.analyze 并 save_analysis;chunker 分段 → chunk_repo.replace_for_article(逐 chunk 行 source_hash 填好)→ task ready/translating → `engine.translate_document(..., on_chunk_done=self._persist_chunk)`;
  - `_persist_chunk(chunk, outcome)`:同协程内:`chunk_repo.update_chunk`(状态/retry/error/translated_result)→ `node_repo.update_many_translation`(该 chunk 节点 translated_content+status)→ `task_repo.update`(completed/failed 计数、progress);写库异常 → 抛 `StorageError` 经回调致命路径中止(aborted_reason="callback_error"),任务行标 FAILED——**不静默**;history:节点已有 translated_content 且内容变化 → history_repo.record(source="engine")。
  - `async def cancel(task_id)`:task 状态 cancelled;已完成 chunk 结果保留(只改状态);进行中的引擎协作取消用 `asyncio.Event`(引擎新增可选 `cancel_event: asyncio.Event | None`,每 chunk 循环检查,置位→剩余 chunk 标 CANCELLED,aborted_reason="cancelled")。
  - 状态机落库:开始 translating、终态 completed(全部成功)/failed(有失败或中止)/cancelled。
- 引擎 Task 5 回调致命路径在此被真实使用。

- [ ] Step 1: 失败测试(内存 sqlite + MockProvider):start 全流程 → 断言库中:chunk 行全部 completed、node 行 translated_content 与内存一致、task 行 progress==1.0 status completed;**逐 chunk 即时性**:注入 provider 使第 2 个 chunk 失败(垃圾 JSON),第 1 个 chunk 已在库中 completed(on_chunk_done 时即查库验证——用回调内查询断言);cancel:3 chunks 中第 1 完成后 cancel_event 置位 → task cancelled、chunk1 库中 completed 保留、chunk2/3 cancelled;history:重跑覆盖已有译文产生 history 行。
- [ ] Step 2: RED → 实现(引擎加 cancel_event,小改 + 测试)→ GREEN;commit `feat: task manager with per-chunk persistence and cancel`。

### Task 10: ImageManager(本地图片复制)

**Files:**
- Create: `src/tech_article_translator/resources/__init__.py`、`resources/image_manager.py`
- Test: `tests/unit/resources/test_image_manager.py`

**Interfaces:**
- `@dataclass ImageCopyResult: copied: list[tuple[str, Path]], missing: list[str], renamed: list[str]`
- `class ImageManager:`  - `collect_local_images(doc: ParsedDocument) -> list[str]`(IMAGE 节点 meta.url 过滤:非 http(s)/data:/绝对路径)
  - `copy_local_images(doc, source_dir: Path, output_dir: Path) -> ImageCopyResult`:相对 source_dir 解析;复制到 output_dir 下**保持原相对路径**(`images/a.png`→`output/images/a.png`);目标已存在且内容不同 → 改名 `a-2.png` 并返回 renamed;源缺失 → 记 missing 不抛;Base64/远程不动。
- Exporter 集成(Task 12 CLI 侧调用,exporter 不改签名)。

- [ ] Step 1: 失败测试(tmp 目录造真实小文件):正常复制保持相对路径;重名不同内容改名;源缺失进 missing;http/data: 不复制;输出目录已含同名同内容 → 跳过不报 renamed。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: local image copy preserving relative paths`。

### Task 11: CLI 集成(tasks/config/--resume/默认持久化/图片复制/日志完善)

**Files:**
- Modify: `main.py`;Create: `tasks/__init__.py` 已有则改
- Test: `tests/acceptance/test_cli_phase2.py`

**Interfaces:**
- `translate` 默认走 TaskManager 持久化(数据库 data/database/tat.sqlite3,AppSettings 加 `database_path` property);`--no-db` 退回 Phase 1 直译模式;`--resume [ARTICLE_ID]`(无 ID 时按输入文件 content_hash 查找);`--task-id` 指定;结束后自动 ImageManager.copy_local_images(source_dir=输入文件父目录)。
- `tasks list [--status X]`:表格打印最近任务(含 progress);`tasks show <id>`:chunk 状态明细。
- `config set-key PROVIDER`(getpass 输入,走 secrets.store_api_key,不回显不落日志);`config test PROVIDER`:起 provider 发一条最小 complete 验证 Key;`config set/get KEY VALUE`:写 app_settings(白名单键:default_provider/style/max_concurrency/target_tokens/export_dir)。
- provider 工厂:`_build_provider` 改为先 `secrets.get_api_key` 兜底环境变量;`--provider deepseek` 临时别名 → OpenAIProvider + base_url https://api.deepseek.com + model deepseek-chat(Phase 5 再做正式类,CLI 先可用)。
- 日志:TaskManager/引擎关键路径补 log(task_id/chunk_id/model/retry/duration)。

- [ ] Step 1: 失败测试:`translate --mock --no-db` 行为同 Phase 1(回归);`translate --mock`(持久化)→ 库文件存在、task 行 completed、输出含图片复制(mock fixture 本地图片缺失→report/输出提示 missing,不失败);`--resume`:首跑制造 1 个失败 chunk(注入不可行——CLI 层改用环境变量 `TAT_FAIL_SEGMENTS=node_id` 供 MockProvider 识别?**否,禁止测试后门**;改为 CLI 集成测试直接操纵 db:跑完 --mock 后把某 chunk 行改 FAILED 再 --resume,断言未重调已完成 chunk(MockProvider 计数 via 环境不可行)→ 简化:resume 后 chunk 全 completed 且 task completed,并用 chunk 行 updated_at 不变证明已完成 chunk 未被重写);`tasks list` 输出含 task id/progress;`config set-key` 写 keyring(monkeypatch 内存 keyring)+ `config test --mock`。
- [ ] Step 2: RED → 实现 → GREEN;commit `feat: cli phase2 wiring tasks config resume image copy`。

### Task 12: 断点续传端到端验收(需求 19.3)+ 全量回归

**Files:**
- Test: `tests/integration/test_resume_e2e.py`

**Interfaces:**
- 场景测试(内存/临时 sqlite + 记调用数的 FakeProvider):
  1. **30% 中断**:5 chunks 跑完 2 个后模拟进程退出(TaskManager 暴露 `stop_after_chunks: int | None` 测试参数?**不后门**——用 cancel_event 在回调里第 2 次置位等价模拟)→ 新 TaskManager 实例 resume → 仅剩 3 chunks 被调用(provider.calls 增量==3),最终 completed,已完成 chunk 的节点 updated_at/译文不变。
  2. **网络中断恢复**:FakeProvider 前 N 次抛 NETWORK 再成功 → 重试后完成,RATE_LIMIT 一次 → sleep(retry_after) 被调用。
  3. **SQLite 写失败**:monkeypatch chunk_repo.update_chunk 抛 sqlite3.OperationalError → 任务 FAILED、aborted_reason callback_error、已完成部分保留在库。
  4. **孤儿 PROCESSING**:直接改库把一个 completed chunk 置 PROCESSING → resume 重跑该 chunk。
- 全量 `uv run pytest` 绿 + live 不受影响;README 增补 Phase 2 用法(命令示例)。

- [ ] Step 1: 写场景测试(RED)。
- [ ] Step 2: 实现/修正至 GREEN;README 更新;commit `feat: resume e2e acceptance and docs`。

---

## 完成标准

- 需求 19.3 四场景自动化通过;`--resume` 实测不重复调用已完成 chunk。
- `uv run pytest` 全绿(预计 230+);live 不回归。
- 七张表 + 迁移 + keyring + 图片复制在 CLI 可用,API Key 不出现在库/日志/源码。

## Self-Review 记录

- 覆盖对照:需求 10.1(RateLimiter/RetryPolicy)10.2(TaskStatus)10.3(Task8/9/12)10.4(Task6)10.5(cancel)十四(Task1-4)18(日志,Task9/11)11.2 本地图片(Task10)→ 全部有任务。
- 类型一致性:CheckpointManager 依赖 Task2/3 的 load_document/load_for_article;TaskManager 消费 Task5 回调;ResumePlan 字段在 Task8 定义、Task9/12 消费。
- 比例:计划/规格比约 0.35,签名与断言为主。
