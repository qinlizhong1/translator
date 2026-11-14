# TechArticleTranslator Phase 3 实施计划(PySide6 桌面 UI)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 交付可运行的 PySide6 桌面应用:左侧导航 + 首页/新建翻译/任务(暂停-恢复-取消)/双栏对照编辑(人工修改-单段重译-导出)/术语管理/模型配置(钥匙串存 Key-测试连接)/系统设置;全部业务经 Phase 2 服务层,进程重启后任务状态可恢复(需求 十五、19.6)。

**Architecture:** 后端 asyncio 独立线程(`AsyncBridge` QThread + 事件循环),UI 线程经 Qt 信号收发结果(线程安全,免 qasync 依赖);页面层只调 `ui/services/`(薄封装 TaskManager/CheckpointManager/仓储/引擎),不直接碰 storage 细节。离屏(QT_QPA_PLATFORM=offscreen)+ pytest-qt 测试。

**Tech Stack:** 新增 PySide6、pytest-qt;沿用既有全部服务。

**Spec:** `需求.txt`(十五、9.3 风格、19.6 UI 测试)

**既有接口(消费):** `TranslationTaskManager.start/resume/cancel`、`CheckpointManager.load/plan_resume`、`TranslationEngine.translate_existing_chunks`(单段重译)、`TerminologyRepository`、`TaskRepository/ChunkRepository`、`secrets.store/get_api_key`、`MarkdownExporter`、`ImageManager`、`AppSettings`。

## Global Constraints

- UI 线程禁止直接 await/阻塞 IO;一律 `AsyncBridge.submit(coro, on_done, on_error)`。
- API Key 输入框 `echoMode=Password`;Key 只进 keyring,不进 app_settings/日志。
- URL 输入框显示但禁用(Phase 5 实现),提示"将在后续版本支持"。
- 人工修改:`is_manually_edited=True` + history(source="manual");自动重试/重译**不得覆盖**人工修改(引擎已保证)。
- 导出按钮复用 MarkdownExporter + ImageManager;完整性失败时提示且不出包。
- 暂停=协作取消(cancel_event,状态 PAUSED 语义用 CANCELLED 行承载并显示"已暂停");恢复=resume;取消=同 cancel 并允许保留成果。
- 测试用 offscreen 平台:`conftest.py` 设置 `QT_QPA_PLATFORM=offscreen`(无头 CI 可跑)。
- 每 UI 页面类可脱离 QApplication 单测服务交互(逻辑在 services,页面只做绑定)。

## Review Focus

1. **后台线程泄漏/双事件循环**:AsyncBridge 停止时 loop.cancel_pending + thread.quit;窗口关闭时任务在途 → 等待或放弃但不崩(T1 测试)。
2. **信号竞态**(任务完成回调先于页面切换):页面切换不解绑导致旧页收信号 → 用 QObject 父子关系自动断连(T5)。
3. **人工修改被静默覆盖**:编辑页保存后点"重新翻译"直接跑 → 重译服务必须拒改 is_manually_edited 节点并提示(T6 测试)。
4. **模型配置把 Key 写进 settings**:settings 白名单拦截已有;UI 层再断言(T8)。
5. **重启恢复**:窗口重开(新 QApplication)后首页/任务页从 DB 重建进行中任务(T10)。

---

# 任务分解

### T1: 依赖 + AsyncBridge + services 骨架

**Files:** `uv add PySide6`、`uv add --dev pytest-qt`;Create `ui/__init__.py`、`ui/workers/__init__.py`、`ui/workers/async_bridge.py`、`ui/services/__init__.py`、`ui/services/app_service.py`;Test `tests/unit/ui/test_async_bridge.py`

**Interfaces:**
- `class AsyncBridge(QObject)`:`started` 后台线程跑 `asyncio.new_event_loop()`;`submit(coro_factory: Callable[[], Coroutine], on_done: Callable|None, on_error: Callable|None) -> None`(完成经自定义信号 `finished=Signal(object, object)` 回 UI 线程);`shutdown() -> None`(cancel 剩余 task、loop.stop、thread.quit/wait,最多等 2s)。
- `class AppService`:聚合 db/TaskManager 工厂;`async def list_tasks()`、`async def get_task(task_id)`、`async def recent_articles()`;持有 `cancel_event` 供任务控制。
- conftest(tests/unit/ui 或顶层):`os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")`。

- [ ] 失败测试:bridge 提交 coro → on_done 收到结果;coro 抛错 → on_error 收异常;shutdown 后 submit 安全 no-op;事件循环确实在非 UI 线程。
- [ ] 实现 → 绿 → commit `feat: async bridge and ui service skeleton`。

### T2: 主窗口 + 导航 + 页面路由

**Files:** `ui/main_window.py`、`ui/pages/__init__.py`、各页占位 QWidget;`main.py` 加 `gui` 子命令;Test `tests/unit/ui/test_main_window.py`

**Interfaces:**
- `class MainWindow(QMainWindow)`:`Sidebar`(QListWidget:首页/新建翻译/翻译任务/文章管理/术语管理/模型配置/系统设置)+ `QStackedWidget`;`switch_to(name: str)`;页面注册表 `PAGES: dict[str, Callable[[], QWidget]]`(惰性构建,注入 service/bridge)。
- `main gui [--db PATH]`:创建 QApplication/bridge/service,退出时 bridge.shutdown()。

- [ ] 失败测试:窗口构建后导航项数=7;switch_to 切换 stacked 索引;每个页面标题正确。
- [ ] 实现 → 绿 → commit `feat: main window with sidebar navigation`。

### T3: services 完整化(任务控制/文章/术语/重译/导出)

**Files:** `ui/services/app_service.py` 扩展;Test `tests/unit/ui/test_app_service.py`

**Interfaces(AppService,全部 async,离屏无需 Qt):**
- `start_translation(path: str, provider_name: str, style: str, target_tokens: int, cancel_event) -> EngineResult`(构造 Article/TaskManager,on_progress 回调经 Signal 转发 `progress = Signal(str, str, int, int)`?→ 简化:`progress_cb: Callable` 参数)
- `resume_translation(article_id, progress_cb)`;`cancel_active()`(置 cancel_event)
- `retranslate_node(article_id, node_id) -> EngineResult`:重建该节点单节点 chunk(复用 Chunker._segments_for_subtree 思路:**直接调用 Chunker 对单 top-level 节点 build**),`translate_existing_chunks`;若节点 `is_manually_edited` → raise `ValueError("人工修改的段落不会被自动覆盖")`。
- `save_manual_edit(article_id, node_id, text)`:history(source="manual") + `update_many_translation(..., is_manually_edited=True)`。
- `export_article(article_id, out_dir) -> ExportResult`、`copy_images(article_id, out_dir)`(从 checkpoint.doc 或 load_document 取 doc)。
- `load_editor_rows(article_id) -> list[EditorRow]`(dataclass:node_id/chapter/原始/译文/status/manually_edited/node_type)。

- [ ] 失败测试(mock provider + 临时 db):start→progress_cb 收到事件且终态 completed;retranslate 正常节点成功且**人工节点抛 ValueError**;save_manual_edit 落库+history;export 产物存在;load_editor_rows 字段齐全。
- [ ] 实现 → 绿 → commit `feat: app service facade for ui`。

### T4: 首页

**Files:** `ui/pages/home_page.py`;Test `tests/unit/ui/test_home_page.py`

**Interfaces:** `HomePage(service, bridge)`:刷新后列出最近任务(标题/状态/进度/时间),"进行中/失败"分组标记;按钮:新建翻译(切页)、继续(→resume)、查看(→任务详情)。

- [ ] 失败测试:注入两条任务记录(一条 translating 一条 completed)→ 列表渲染两行且状态文案正确;点击"新建翻译"发出 `navigate = Signal(str)`("new_translation")。
- [ ] 实现 → 绿 → commit `feat: home page`。

### T5: 新建翻译页 + 任务进度页(暂停/恢复/取消)

**Files:** `ui/pages/new_translation_page.py`、`ui/pages/tasks_page.py`;Test `tests/unit/ui/test_new_translation_page.py`、`test_tasks_page.py`

**Interfaces:**
- NewTranslationPage:文件选择(QFileDialog)+ 拖放(acceptDrops,校验 .md)+ 粘贴文本框(二选一:有文件用文件,否则粘贴入库为 source_type="paste")+ 风格下拉(STYLES)+ 模型下拉(来自 providers 设置)+ 目标 token 微调 + URL 输入(disabled,占位提示)+ 开始按钮 → `bridge.submit(service.start_translation...)` → 跳任务页。
- TasksPage:任务列表(自动刷新 1s QTimer,仅活跃时)+ 详情区(进度条、完成/失败计数、chunk 状态表)+ 按钮 暂停(cancel_event,任务行状态→"已暂停")/恢复(resume)/取消(cancel_event+task.cancel)。
- 进度:`progress_cb` 经 `AsyncBridge` 信号回 UI 追加日志行。

- [ ] 失败测试:NewTranslation 拖入 .md → 路径标签更新;开始后 navigate("tasks") 且 service.start_translation 被 mock 调用参数正确。TasksPage:注入 mock service 数据 → 进度条值正确;点暂停 → service.cancel_active 被调;点恢复 → resume_translation 被调。
- [ ] 实现 → 绿 → commit `feat: new translation and tasks pages with controls`。

### T6: 双栏对照编辑页

**Files:** `ui/pages/editor_page.py`;Test `tests/unit/ui/test_editor_page.py`

**Interfaces:**
- `EditorPage(service, bridge)`:打开 article → 左侧章节列表(QListWidget,chapters)→ 右侧滚动区:每个可译节点一行两列(QPlainTextEdit 原文只读 / QPlainTextEdit 译文可编辑;人工修改过的行标记"已人工编辑",失败行红标+issues tooltip)。
- 保存按钮:diff 检测改动行 → `save_manual_edit`;重译按钮(行级):选中行 → `retranslate_node`,人工行按钮禁用并提示;导出按钮 → QFileDialog 目录 → `export_article + copy_images`。
- `navigate`/`notify` 信号。

- [ ] 失败测试:构造 3 节点 article(1 正常完成、1 失败、1 人工)→ 行渲染数=3、失败行样式标记、人工行重译按钮 disabled;修改译文点保存 → service.save_manual_edit 调用次数=1(仅改动行);导出 → service.export_article 参数正确。
- [ ] 实现 → 绿 → commit `feat: side by side editor page`。

### T7: 术语管理页

**Files:** `ui/pages/terminology_page.py`;Test `tests/unit/ui/test_terminology_page.py`

**Interfaces:** QTableWidget(源/译文/作用域/领域/优先级/启用)+ 增删改 + CSV 导入/导出(QFileDialog)+ 冲突检测按钮(列出 `detect_conflicts`);持久化经 TerminologyRepository(bridge 提交)。

- [ ] 失败测试:加载 2 词条渲染 2 行;点新增 → 空行进入编辑;保存调 repo.upsert;导入 CSV 后表格刷新计数。
- [ ] 实现 → 绿 → commit `feat: terminology management page`。

### T8: 模型配置页 + 系统设置页

**Files:** `ui/pages/providers_page.py`、`ui/pages/settings_page.py`;Test `tests/unit/ui/test_providers_page.py`

**Interfaces:**
- ProvidersPage:providers 列表(app_settings 键 `providers`=[{name,base_url,model,max_output_tokens,timeout}])+ 表单;API Key 行 `QLineEdit(Password)` 只写不回显(secrets.store_api_key);测试连接按钮 → 构造 provider 发一条 `complete("ping","ping")` → 成功/失败提示;默认模型下拉写 `default_provider`。
- SettingsPage:风格/目标 token/导出目录/数据库路径(只读);保存走 settings 白名单。
- [ ] 失败测试:新增 provider 表单保存后 settings["providers"] 含该项且**不含 api_key 字段**;Key 输入框 echoMode==Password;测试连接按钮调用注入的 fake factory 成功显示"连接成功"。
- [ ] 实现 → 绿 → commit `feat: providers and settings pages`。

### T9: 文章管理页 + gui 命令装配

**Files:** `ui/pages/articles_page.py`;`main.py gui` 完善;Test `tests/unit/ui/test_articles_page.py`

**Interfaces:** 文章列表(标题/来源/状态/更新时间)→ 双击打开编辑页(navigate("editor", article_id));删除按钮(确认框,级联 DB 删除)。
- gui 命令把 article_id 路由参数接通(EditorPage.open_article)。

- [ ] 失败测试:两篇文章渲染;双击行 → navigate 信号带 article_id;删除确认后 repo 行数减一。
- [ ] 实现 → 绿 → commit `feat: articles page and gui wiring`。

### T10: UI 端到端验收(19.6)+ 交付

**Files:** `tests/acceptance/test_ui_e2e.py`;README 更新

**场景(mock provider + offscreen + 临时 db):**
1. 新建翻译(选文件)→ 自动跳任务页 → 进度到 100%;
2. 暂停(注入 cancel)→ 状态"已暂停",进度<100%;恢复 → 100%;
3. 打开编辑页 → 修改一段保存 → DB is_manually_edited + history;重译失败段 → completed;
4. 导出 → article.zh-CN.md 存在、完整性 ok;
5. 模拟重启:新建第二个 AppService+MainWindow(同 db)→ 首页显示历史任务,编辑页人工修改仍保留。
- README:安装(uv sync)、`tech-article-translator gui`、界面功能说明。

- [ ] 场景测试(RED→GREEN);`uv run pytest` 全绿;commit `feat: ui acceptance and docs`。

---

## 完成标准
- `uv run python -m tech_article_translator gui` 打开可用窗口(真实运行冒烟);
- 19.6 十项交互中文件导入/新建/暂停/恢复/取消/重译/编辑/导出/重启 自动化覆盖(URL 输入 Phase 5);
- 全量测试绿;live 不回归。

## Self-Review 记录
- 覆盖对照:15.1(T2)15.2(T4)15.3(T5,URL 禁用已裁定)15.4(T5)15.5(T6)15.6(T8)术语页(T7)文章管理(T9)19.6(T10)→ 全覆盖。
- 类型一致性:AsyncBridge 信号是唯一跨线程通道;AppService 为页面唯一后端入口;EditorPage 消费 T3 的 EditorRow。
- 比例:以页面行为断言为主,不抄控件树。
