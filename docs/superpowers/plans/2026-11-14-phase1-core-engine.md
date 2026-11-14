# TechArticleTranslator Phase 0-1 实施计划(架构 + 核心翻译引擎)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 搭建 TechArticleTranslator 项目骨架,并实现"Markdown 解析 → 行内保护 → 智能分段 → 全文分析 → 术语匹配 → 分段翻译 → 结构重组 → 导出"的核心翻译引擎,以 CLI + 自动化测试验证(需求 Phase 0 + Phase 1)。

**Architecture:** 程序持有文档结构的唯一权威:markdown-it-py 解析出带行号区间的节点树,受保护结构(代码/公式/图片URL/链接目标/表格结构)以原始字节保存、翻译后按行号区间原样回写;仅提取可翻译文本片段(segment),行内敏感元素替换为 ⟦Pn⟧ 占位符;AI 只收到 segment 列表并按 JSON 返回 segment_id → 译文,程序校验覆盖率和占位符完整性后写回节点。Provider 层抽象四类模型调用,统一错误分类驱动重试策略。

**Tech Stack:** Python ≥3.12 / uv / markdown-it-py + mdit-py-plugins / Pydantic v2 / pydantic-settings / openai SDK(AsyncOpenAI)/ httpx / pytest + pytest-asyncio + respx / argparse(CLI)。

**Spec:** `/Users/doushabao/selftools/translator/需求.txt`

## Global Constraints

- Python 3.12+(`.python-version` 固定 3.12;本机已有 cpython-3.12.13),uv 管理依赖,包名 `tech-article-translator`,导入名 `tech_article_translator`。
- macOS Apple Silicon 本地运行;不部署本地模型;只用云端官方 API;禁止 Playwright/Selenium 模拟网页对话。
- 禁止用正则处理整篇 Markdown(结构解析必须走 markdown-it token/AST;行内句子边界切分允许保守正则)。
- 禁止让模型重写整篇 Markdown;禁止把 API Key 写入源码/日志/普通配置文件;禁止用假模型输出冒充真实翻译(Mock Provider 仅用于测试与 `--mock` 流水线验证,输出带明显标记)。
- 翻译前后必须程序校验:图片数量/顺序/URL、代码块、数学公式、链接目标、标题层级、表格结构、节点顺序完全一致。
- 运行数据放 `data/`(articles/images/exports/database/logs),`.gitignore` 排除 `data/`、`.env`。
- 每个任务以 conventional commit 提交(`feat:`/`test:`/`chore:`)。
- 真实 API 测试统一标记 `@pytest.mark.live`,默认跳过(`-m live` 显式运行),禁止在普通测试里伪造真实响应。
- 用户可见文案与文档用中文;代码标识符、日志、commit message 用英文。

## Review Focus(规格未明说但最容易咬人的五类输入,及对应钉死测试)

1. **模型破坏占位符**(⟦P0⟧ 丢失、改写成 `[P0]`/`⟦P 0⟧`)→ Task 4 `restore` 必须报告 missing/altered,Task 16 引擎据此判定 chunk 失败并重试。
2. **表格结构漂移**(列数变化、对齐行被翻译)→ Task 5 `TableCodec` 维度校验抛 `TableStructureError`,对齐行原样保留。
3. **行尾与编码边界**(文末无换行、CRLF、全角字符、连续空行)→ Task 7 重组器用 `splitlines(keepends=True)` 按行区间回写,未翻译文档必须字节级还原。
4. **无标题的超长章节**(全文一个 30000 词段落群)→ Task 9 分段器在目标 token 超限时回退到段落边界,超长单段落按句子边界切成多个 segment(`n0012#s0`),译文按切割时消耗的分隔符拼回。
5. **JSON 被包裹或截断**(markdown 代码栏包裹、前后缀解释文字、`finish_reason=length`)→ Task 13 修复阶梯(剥代码栏→截取首尾花括号平衡段→去尾逗号,最多 2 次),Task 12 检测 `finish_reason=length` 抛 `OUTPUT_TRUNCATED`,不允许把残缺 JSON 存为成功。

---

# Phase 0 架构设计(需求第二十三章第三、四步交付物)

## 模块依赖关系(自底向上)

```
core(config/exceptions/logger/events)
  ↑
models(article/document/chunk/translation/terminology —— Pydantic 领域模型)
  ↑
parsers(frontmatter → markdown_parser)            ── 产出 ParsedDocument(节点树+行号区间)
  ↑
translation(inline_protector → block_codec/list+quote, table_codec → reassembler,
            tokens/chunker → prompt_manager → analyzer, terminology_manager,
            response_parser → translation_engine)
  ↑                                    ↑
providers(base → mock / openai ……)    export(markdown_exporter, report_generator)
  ↑                                    ↑
tasks(调度/断点续传, Phase 2)  →  storage(SQLite, Phase 2)  →  ui(PySide6, Phase 3)
  ↑
main.py(CLI, Phase 1)/ ui.main_window(Phase 3)
```

规则:上层依赖下层接口;parsers/translation 不 import 任何具体 provider;providers 不 import parsers;UI 只调用 translation/tasks 服务层。

## 核心流水线

```
输入文本 → frontmatter 分离 → markdown-it 解析 → 节点树(唯一ID/行号区间/章节/可译标记)
  → InlineProtector(占位符) + TableCodec/ListCodec(segment 提取)
  → ArticleAnalyzer(章节索引→短文单次/长文分批→汇总 ArticleAnalysis)
  → TerminologyManager(按 chunk 文本检索相关术语快照)
  → Chunker(章节>标题>段落边界,token 预算)
  → TranslationEngine(逐 chunk:Prompt→Provider→ResponseParser→占位符还原→Codec 写回节点)
  → Reassembler(按行号区间回写,未翻译节点保留原文)
  → MarkdownExporter(article.zh-CN.md + translation-report.json)
```

## 关键设计决策

- **D1 节点与行号区间**:markdown-it token 的 `token.map` 提供 [start_line, end_line)。顶层节点持有互斥有序的行号区间,完整覆盖全文(区间之间的空行原样保留)。受保护节点的最终内容 = 原始行字节,不经过任何序列化,保证"代码/公式/HTML 逐字节不变"。
- **D2 翻译单元 = segment**:节点 1..n 个 segment。段落/标题/列表项 = 1 个(经占位符保护);表格 = 每个非空单元格一个(`{node_id}#r{r}c{c}`);超长段落按句子切分(`{node_id}#s{i}`)。AI 只见 segment 列表,JSON 返回 `segment_id → translated_text`,映射回节点由程序完成(满足需求 9.5)。
- **D3 占位符**:行内代码/行内公式/链接与图片的 URL/脚注引用/autolink/HTML 标签 → `⟦P{n}⟧`(U+27E6/U+27E7,模型几乎不会误写)。`<kbd>/<code>/<samp>/<var>` 整体保护(含内部文字),其余 HTML 标签只保护标签本身。还原后校验 missing/altered。
- **D4 容器节点**:blockquote 解析出子节点(记录前缀 `>`);list 的每个叶子 item 为子节点。子节点译文经 codec 重组回父节点 raw,重组器只认顶层节点区间。
- **D5 Token 估算**:无可靠通用计数 API,采用保守启发式 `tokens ≈ ascii_chars/4 + non_ascii_chars`(CJK 按 1 字 ≈1 token 计),Provider 可覆写 `estimate_tokens`。分段预算留 25% 余量;上下文超限错误由 Provider 错误分类捕获后触发再分段(Phase 1 记录 issue,自动再分段 Phase 2 完善)。
- **D6 Provider 抽象**:需求 9.1 四方法 + `complete(system, user, json_mode)`;统一 `ProviderError(kind)` 分类:AUTH/RATE_LIMIT(retry_after)/CONTEXT_OVERFLOW/OUTPUT_TRUNCATED/INVALID_RESPONSE/NETWORK/TIMEOUT/UNKNOWN。DeepSeek/GLM 均为 OpenAI 兼容协议,Phase 5 复用 `OpenAICompatProvider` 基类。
- **D7 上下文衔接**:每 chunk 携带全文摘要 + 当前章节标题/摘要 + 前一 chunk 尾部(≤ `context_summary_chars`,原文+译文各半)+ chunk 相关术语快照。Phase 1 默认顺序执行(concurrency=1)保证上文可得;并发>1 时上文退化为前 chunk 原文尾部,配置项说明此取舍。
- **D8 状态**:Phase 1 领域对象内已有 `translation_status`(PENDING/TRANSLATING/COMPLETED/FAILED/SKIPPED),引擎结果全量返回;SQLite 持久化与断点续传在 Phase 2 落地,表结构按需求 14.1-14.7。

## 技术风险与对策

| 风险 | 对策 |
|---|---|
| 模型输出破坏占位符/结构 | 还原校验 + 整 chunk 重试,失败标记人工处理,绝不静默保存 |
| JSON 输出不可靠 | json_object 模式 + 修复阶梯 + 有限重试(需求 9.5) |
| markdown-it 插件差异(footnote/dollarmath 来自 mdit_py_plugins) | Task 3 专门测试钉死 |
| 表格/列表重建漂移 | Codec 维度/标记计数校验,不符即失败 |
| Token 估算偏差导致超限 | 保守系数 + CONTEXT_OVERFLOW 错误显式上报 |
| 30000 词文章成本 | 默认并发 1、目标 2800 token/chunk、章节分批分析 |

## 阶段路线图(每阶段开工前另出详细计划文档)

- **Phase 1(本计划)**:核心引擎 + CLI,mock 与 live 双模式测试。
- **Phase 2**:SQLite(aiosqlite)+ 迁移、翻译任务调度(asyncio 信号量/限速/指数退避/429)、断点续传、keyring 存 API Key、日志完善。
- **Phase 3**:PySide6 桌面 UI(主窗口/首页/新建/任务/双栏编辑/术语/模型配置)。
- **Phase 4**:质量检查(结构校验器、图片完整性、术语一致性、AI 语义检查、翻译报告)。
- **Phase 5**:DeepSeek/GLM Provider、URL 提取(Trafilatura)、图片下载、HTML 导入、ZIP 导出、更多风格。
- **Phase 6**:长文/断点/UI/异常全套验收测试 + README 与文档交付。

---

# Phase 1 任务分解

### Task 1: 项目脚手架

**Files:**
- Create: `pyproject.toml`, `.python-version`, `.gitignore`, `.env.example`, `README.md`(简stub)
- Create: `src/tech_article_translator/__init__.py`, `__main__.py`(占位)
- Create: `src/tech_article_translator/core/config.py`, `core/exceptions.py`, `core/logger.py`
- Create: `docs/architecture.md`(内容取自本计划 Phase 0 章节)
- Test: `tests/unit/test_sanity.py`, `tests/conftest.py`

**Interfaces:**
- Produces: `core.config.AppSettings`(pydantic-settings:`data_dir: Path = ./data`、`export_dir`、`log_level: str = "INFO"`,自动创建目录);`core.exceptions.TranslationAppError`(基类);`setup_logging(level, log_dir) -> None`;包可 `import tech_article_translator`。
- 依赖声明(pyproject `[project.dependencies]`):markdown-it-py、mdit-py-plugins、pydantic、pydantic-settings、openai、httpx;`[dependency-groups.dev]`:pytest、pytest-asyncio、respx。pytest 配置 `asyncio_mode = "auto"`、markers `live`。

- [ ] **Step 1: 初始化项目**
  `uv init --package . --name tech-article-translator --python 3.12`,然后改写 `pyproject.toml` 为上述依赖与 pytest 配置;写 `.gitignore`(排除 `data/`、`.env`、`__pycache__`、`.venv`、`*.sqlite3`);`.env.example` 含 `TAT_OPENAI_API_KEY=`、`TAT_OPENAI_BASE_URL=` 注释项。
- [ ] **Step 2: 写失败测试** `tests/unit/test_sanity.py`:断言 `AppSettings().data_dir` 存在且为 Path;`TranslationAppError` 是 Exception 子类;`setup_logging` 返回 None 且在 `data/logs/` 产生日志文件。
- [ ] **Step 3: 运行** `uv run pytest tests/unit/test_sanity.py -v` → FAIL(import error)。
- [ ] **Step 4: 实现** `core/config.py`(AppSettings + `get_settings()` lru_cache)、`core/exceptions.py`(仅基类)、`core/logger.py`(logging 到控制台 + RotatingFileHandler)。`__main__.py` 暂为 `print("TechArticleTranslator")`。
- [ ] **Step 5: 验证** `uv run pytest -v` 全绿;`uv run python -m tech_article_translator` 打印占位信息;`git init && git add -A && git commit -m "chore: scaffold project with uv, core config, logging"`。

### Task 2: 领域模型

**Files:**
- Create: `src/tech_article_translator/models/__init__.py`(re-export)、`models/article.py`、`models/document.py`、`models/chunk.py`、`models/translation.py`、`models/terminology.py`
- Test: `tests/unit/models/test_models.py`

**Interfaces:**
- `models/document.py`:`NodeType(str, Enum)`:yaml_front_matter/heading/paragraph/image/code_block/mermaid_block/math_block/table/blockquote/list/list_item/html_block/html_inline/footnote_def/link/math_inline/inline_code/document(后五类与 inline 相关,供 protector 标注,解析器不产出顶层节点);`NodeTranslationStatus(str, Enum)`:pending/translating/completed/failed/skipped;`DocumentNode(BaseModel)`:`node_id: str`、`node_type: NodeType`、`parent_id: str | None = None`、`sequence: int`、`chapter_id: str`、`raw: str`、`line_start: int = -1`、`line_end: int = -1`(顶层节点为 [start, end) 半开区间,嵌套为 -1)、`is_translatable: bool = True`、`translation_status: NodeTranslationStatus = pending`、`translated_content: str | None = None`、`is_manually_edited: bool = False`、`meta: dict = {}`(heading 存 `level`,code 存 `lang`,list_item 存 `marker`/`indent`,image 存 `url`/`alt`);`Chapter(BaseModel)`:`chapter_id/title/heading_node_id: str|None/summary: str = ""`;`ParsedDocument(BaseModel)`:`source_text: str`、`frontmatter_raw: str | None`、`nodes: list[DocumentNode]`(全文档拍平,含嵌套,按 sequence 排序)、`chapters: list[Chapter]`;property `top_level_nodes`。
- `models/chunk.py`:`ChunkStatus(str, Enum)`:pending/processing/completed/failed/retrying/cancelled;`TranslationChunk(BaseModel)` 字段按需求 7.3:`chunk_id/article_id/chapter_id/sequence:int/source_node_ids:list[str]/source_text/estimated_input_tokens:int/estimated_output_tokens:int/previous_context:str=""/terminology_snapshot:list[TerminologyEntry]=[]/segments:list[TranslatableSegment]=[]/translation_status/translated_result: ChunkTranslationResult | None = None`;`ChunkConfig(BaseModel)`:`max_input_tokens=60000`、`max_output_tokens=8192`、`target_tokens_per_chunk=2800`、`min_chunk_tokens=200`、`context_summary_chars=1200`、`max_concurrency=1`。
- `models/translation.py`:`TranslatableSegment(segment_id/node_id/text/kind: str = "text")`;`SegmentTranslation(segment_id/translated_text/issues:list[str]=[])`;`ChunkTranslationResult(chunk_id/translations:list[SegmentTranslation]/issues:list[str]=[])`;`ArticleAnalysis(article_title/domain/summary/translation_style/chapters:list[ChapterAnalysis]/terminology:list[TerminologySuggestion])`;`ChapterAnalysis(chapter_id/title/summary)`;`TerminologySuggestion(source/target/description="")`。
- `models/terminology.py`:`TerminologyScope`:global/domain/article;`TerminologyEntry(id:str/source_term/target_term/scope=global/domain:str=""/description=""/priority:int=0/enabled:bool=True)`,校验 `source_term` 非空。
- `models/article.py`:`Article(id/title/source_type: literal["markdown","html","url","paste"]/source_path:str|None/source_url:str|None/original_content/original_content_hash/language="en"/status="created"/created_at/updated_at)`,`content_hash` 为 sha256 hex。

- [ ] **Step 1: 写失败测试**:枚举值精确匹配(如 `NodeType.CODE_BLOCK == "code_block"`);`DocumentNode(node_id="n0001", node_type=NodeType.PARAGRAPH, sequence=0, chapter_id="ch000", raw="hi")` 合法;缺 `node_id` 抛 ValidationError;`TerminologyEntry(source_term="")` 抛 ValidationError;`ParsedDocument.top_level_nodes` 过滤 `parent_id is None`。
- [ ] **Step 2: 运行确认 FAIL**(`uv run pytest tests/unit/models -v`)。
- [ ] **Step 3: 实现五个模型文件**(纯 Pydantic,无 IO)。
- [ ] **Step 4: 运行 PASS;commit** `feat: add core domain models`。

### Task 3: Markdown 解析器(节点树 + 行号区间)

**Files:**
- Create: `src/tech_article_translator/parsers/__init__.py`、`parsers/frontmatter.py`、`parsers/markdown_parser.py`
- Modify: `core/exceptions.py`(加 `ParseError(TranslationAppError)`)
- Test: `tests/unit/parsers/test_frontmatter.py`、`test_markdown_parser.py`
- Fixture: `tests/fixtures/sample_article.md`(必须覆盖需求 19.1 全部 17 类元素:多级标题/段落/本地图片/远程图片/图片说明/Java 代码块/Python 代码块/表格/超链接/行内代码/LaTeX 行内+块级/Mermaid/引用块/有序+无序列表/脚注/HTML 标签)

**Interfaces:**
- `frontmatter.py`:`split_frontmatter(text: str) -> tuple[str | None, str]`(返回 (frontmatter 原文含围栏, 余文);无 frontmatter 返回 (None, text))。
- `markdown_parser.py`:`class MarkdownParser: def parse(self, text: str) -> ParsedDocument`。内部 `MarkdownIt("gfm-like").use(footnote_plugin).use(dollarmath_plugin)`(mdit_py_plugins)。产出规则:
  - 顶层 token 流中 `token.map` 非空者建顶层节点,区间互斥递增;区间之间的源行不属任何节点(空行等,重组时原样保留);`node_id = f"n{seq:04d}"`,`sequence` 全树递增。
  - heading:level→meta;fence:lang=="mermaid"→mermaid_block 否则 code_block;dollarmath 块→math_block;table→table(网格存 meta.grid);html_block→html_block;hr/blockquote→blockquote(递归子节点,子节点 raw 为剥离 `>` 前缀后的行,meta 记 prefix);bullet_list/ordered_list→list,每个 leaf list_item 为子节点(raw 为 item 首段行,meta.marker/indent);单独图片段落→image(meta.url/alt);footnote 引用块开放→footnote_def。
  - 章节:首个 heading 前为 `ch000`(title=""),之后每个 heading 开新章 `ch{n:03d}`,chapter.title=heading 文本。
  - `is_translatable` 按需求 5.2:code_block/math_block/mermaid_block/html_block/yaml_front_matter→False;heading/paragraph/image(alt)/table/blockquote 子节点/list_item/footnote_def→True。
- Produces(被后续所有任务消费):`ParsedDocument`、`MarkdownParser.parse`。

- [ ] **Step 1: 写 frontmatter 测试**:有/无 frontmatter、`---` 出现在正文中不当 frontmatter(首行才有效)。
- [ ] **Step 2: 确认 FAIL → 实现 `split_frontmatter`(首行 `---` 匹配至下一独立 `---` 行)→ PASS。**
- [ ] **Step 3: 写解析器测试**(对 `sample_article.md`):
  ```python
  doc = MarkdownParser().parse(fixture_text)
  types = [n.node_type for n in doc.top_level_nodes]
  assert NodeType.CODE_BLOCK in types and NodeType.MERMAID_BLOCK in types
  # 顶层区间互斥、递增、覆盖至文末;节点 id 唯一
  # code/math/html/mermaid/frontmatter 节点 is_translatable is False
  # heading 节点数 == len(doc.chapters) - (1 if 首章无标题 else 0)
  # blockquote/list 有 parent_id 指向容器;image 节点 meta.url 与原文一致
  ```
  另加最小内联样例:`$$E=mc^2$$`、`$x_i$`、`[^1]` 脚注定义各产出正确类型。
- [ ] **Step 4: 确认 FAIL → 实现 MarkdownParser(token 流两遍:先建顶层区间,再对容器递归)→ PASS。**
- [ ] **Step 5: commit** `feat: markdown parser producing line-ranged node tree`。

### Task 4: 行内保护器(占位符)

**Files:**
- Create: `src/tech_article_translator/translation/__init__.py`、`translation/inline_protector.py`
- Test: `tests/unit/translation/test_inline_protector.py`

**Interfaces:**
- `ProtectedInline(BaseModel)`:`protected_text: str`、`placeholders: dict[str, str]`(占位符→原文片段)。
- `RestorationResult(BaseModel)`:`text: str`、`missing: list[str]`、`altered: list[str]`、`ok: bool`(= 无 missing 且无 altered)。
- `class InlineProtector:`  - `def protect(self, text: str) -> ProtectedInline`:内部用 `MarkdownIt().parseInline` 得 token,替换:code_span、math_inline(dollarmath inline)、link/image 的 destination(`[文本](⟦P0⟧)`、`![alt](⟦P0⟧)`,文本/alt 保留)、`[^id]` 脚注引用、autolink、html_inline 标签;`kbd/code/samp/var` 标签整体(含内文)保护。占位符从 `⟦P0⟧` 递增。
  - `def restore(self, translated: str, placeholders: dict[str, str]) -> RestorationResult`:精确匹配还原;扫描 `⟦[^⟧]*⟧` 找出译文里出现但不在 placeholders 的疑似被改写占位符记入 altered。
- Consumes: Task 3 的 markdown-it 环境。

- [ ] **Step 1: 写失败测试**:
  ```python
  p = InlineProtector().protect("Use `pip install` and $x_1$ here, see [docs](https://a.b/c).")
  assert "pip install" not in p.protected_text and "$x_1$" not in p.protected_text
  assert "https://a.b/c" not in p.protected_text
  assert "[docs](" in p.protected_text  # 链接文字保留
  r = InlineProtector().restore(p.protected_text, p.placeholders)
  assert r.ok and "pip install" in r.text
  # 破坏场景:译文丢失一个占位符 → missing 非空;⟦P0⟧ 被改成 ⟦P0 ⟧ → altered 非空
  ```
  另测图片 `![alt](img.png)`、`<kbd>Ctrl</kbd>`、`<em>hi</em>`(标签保护、内文保留)、脚注引用 `[^1]`。
- [ ] **Step 2: FAIL → 实现(token 遍历 + 递增编号;不改正文其余字符)→ PASS → commit** `feat: inline protector with placeholders`。

### Task 5: 表格编解码

**Files:**
- Create: `src/tech_article_translator/translation/table_codec.py`
- Modify: `core/exceptions.py`(加 `TableStructureError`)
- Test: `tests/unit/translation/test_table_codec.py`

**Interfaces:**
- `class TableCodec:`  - `def extract(self, node: DocumentNode) -> list[TranslatableSegment]`:segment_id = `f"{node.node_id}#r{r}c{c}"`(r=0 为表头行;对齐行不计;空单元格跳过);text 为单元格文本(占位符已由上层先行保护——调用顺序:engine 先对单元格文本跑 InlineProtector,再组 segment;本 codec 只管网格)。
  - `def rebuild(self, node: DocumentNode, translations: dict[str, str]) -> str`:返回新 raw;列数/行数与原表一致,对齐行原样;单元格内容按原文前后空白宽度最小替换;遇 `\|` 转义保持;维度不符或 segment 缺失(除空格跳过项)抛 `TableStructureError`。
- Consumes: `DocumentNode.meta["grid"]`(Task 3)。

- [ ] **Step 1: 失败测试**:对含 3×3 表(含空单元格、`\|` 转义、对齐行 `|:---|---:|`)的节点:`extract` 返回 8 个 segment(跳过空格);`rebuild` 空字典抛错;全量回填后 `rebuild(...) == node.raw`(空翻译恒等:用原文回填);行/列数错误数据抛 `TableStructureError`;对齐行逐字符不变。
- [ ] **Step 2: FAIL → 实现(逐行 split('|') 注意转义,记录每 cell 前导空白)→ PASS → commit** `feat: table codec with dimension validation`。

### Task 6: 列表/引用编解码

**Files:**
- Create: `src/tech_article_translator/translation/block_codec.py`
- Test: `tests/unit/translation/test_block_codec.py`

**Interfaces:**
- `class ListCodec:`  - `extract(items: list[DocumentNode]) -> list[TranslatableSegment]`(每 leaf item 一个 segment,segment_id=f"{item.node_id}#it",text=item.raw 去掉 marker/缩进)。
  - `rebuild(container_raw: str, items: list[DocumentNode], translations: dict[str, str]) -> str`:逐 item 用译文替换其首行文本部分,marker(`-`/`*`/`1.`)与缩进逐字节保留;item 数量不符抛 `BlockStructureError`(加进 exceptions)。
- `class QuoteCodec:`  - `rebuild(container_raw: str, children_finals: list[str]) -> str`:对每个子节点最终内容按原前缀深度(`>`/`>>`)重新加前缀;子节点数不符抛 `BlockStructureError`。
- Consumes: Task 3 的 list/list_item/blockquote 节点结构。

- [ ] **Step 1: 失败测试**:无序+有序+嵌套两层列表:extract 数量=叶子项数;rebuild 用原文回填恒等 `== container_raw`;有序列表编号不被改动(`3.` 保持 `3.`);嵌套缩进保留;块引用 `> text` / `>> deep` 前缀重建正确;数量错配抛异常。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: list and quote codecs`。

### Task 7: 重组器

**Files:**
- Create: `src/tech_article_translator/translation/reassembler.py`
- Test: `tests/unit/translation/test_reassembler.py`

**Interfaces:**
- `def reassemble(doc: ParsedDocument) -> str`:按 `source_text` 的 `splitlines(keepends=True)` 构建;遍历顶层节点(按 line_start 升序),区间行替换为该节点 `translated_content if translated_content is not None else node.raw`;区间外行原样;返回完整文本。
- Consumes: Task 3 `ParsedDocument`;由 Task 16 引擎在调用前完成"子节点译文→父容器 translated_content"折叠。

- [ ] **Step 1: 失败测试**:①全部节点未翻译 → 输出与 `source_text` **逐字节相等**(含文末无换行、CRLF 样例各一);②某段落 translated_content="中文。" → 仅该区间变化,其余字节不变;③连续空行区间保留;④节点乱序输入不崩溃(先排序)。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: line-range reassembler`。

### Task 8: Token 估算器

**Files:**
- Create: `src/tech_article_translator/providers/__init__.py`、`providers/tokens.py`
- Test: `tests/unit/providers/test_tokens.py`

**Interfaces:**
- `class TokenEstimator: def estimate(self, text: str) -> int`:`sum(1 for c in text if ord(c) > 127) + (ascii_count // 4)`;`estimate_ratio(text)->float` 供测试;无状态,后续 Provider 可覆写。

- [ ] **Step 1: 失败测试**:`estimate("")==0`;`estimate("a"*400)==100`;纯中文 100 字 ≥100;混合文本介于两者启发式之间(断言精确值,公式钉死)。
- [ ] **Step 2: FAIL → 实现(3 行)→ PASS → commit** `feat: conservative token estimator`。

### Task 9: 智能分段器

**Files:**
- Create: `src/tech_article_translator/translation/chunker.py`、`translation/sentence_splitter.py`
- Test: `tests/unit/translation/test_chunker.py`、`tests/unit/translation/test_sentence_splitter.py`

**Interfaces:**
- `class SentenceSplitter: def split(self, text: str, max_tokens: int, estimator) -> list[str]`:按句末标点(`.!?` 后随空白+大写/数字,保守正则)切句;单句仍超限按空格词边界二分;不得丢弃空白(记录拼接分隔符,`join()` 恒等原文:`"".join(parts_with_seps) == text`)。
- `class Chunker: def __init__(self, config: ChunkConfig, estimator: TokenEstimator); def build_chunks(self, doc: ParsedDocument, article_id: str) -> list[TranslationChunk]`。算法:遍历顶层节点,维护当前 chunk;①遇新章节且当前 chunk ≥ min_chunk_tokens → 封盘;②加入节点后超 target → 在该节点前封盘(protected 节点整体携带,绝不切开);③段落自身 > max_input/2 → SentenceSplitter 切成多 segment(同一 node_id,#s0..);④chunk 达 max_input_tokens 强制封盘。填字段:source_text=成员节点 raw 按序拼接、segments=全部可译 segment(段落/标题经 InlineProtector.protect 后的 protected_text 作为 segment text,表格经 TableCodec.extract,列表经 ListCodec.extract)、chapter_id=首成员章节、sequence 递增、estimated_*_tokens。
- Consumes: Tasks 3/4/5/6/8。Produces: `build_chunks`(Task 16 调用)。

- [ ] **Step 1: 失败测试**(sentence_splitter):拼接恒等;句子数符合构造样例;超长单句按词界二分不丢字符。
- [ ] **Step 2: 失败测试**(chunker):多章节文章 → 每个 chunk 不跨章节(除非单章节超 max_input);代码块永不与相邻文本拆到不同 chunk 之外被切开(即 code_block 节点完整属于恰一个 chunk);所有 chunk 的 source_node_ids 并集 = 顶层节点全集且无重复(顺序保持);每 chunk estimated_input_tokens ≤ max_input_tokens;目标词数 2000 词文章按 target 产生 ≥2 chunks;表格节点 segment 以 `#r` 命名;超长段落产生 `#s0` 序列且拼接恒等。
- [ ] **Step 3: FAIL → 实现 → PASS → commit** `feat: ast-aware chunker with sentence fallback`。

### Task 10: 提示词管理器

**Files:**
- Create: `src/tech_article_translator/translation/prompt_manager.py`
- Test: `tests/unit/translation/test_prompt_manager.py`

**Interfaces:**
- `STYLE_PRESETS: dict[str, str]`:键 `professional/natural/faithful/popular`,值为中文风格描述;`custom` 走用户提示词。
- `TRANSLATION_RULES: str` = 需求 9.3 的 15 条规则**逐字**内嵌(测试逐字比对首尾条)。
- `class PromptManager:`  - `build_translation(chunk, context: TranslationContext) -> tuple[str, str]`(system, user):system = 翻译家角色 + TRANSLATION_RULES + 风格 + 占位符规则("⟦Pn⟧ 为受保护内容,必须原样保留,不得翻译、增删、改写");user = 全文摘要/章节标题/章节摘要/前文上下文/术语表(源→目标 两列表)/segment 列表(JSON,含 segment_id 与 text)/输出 JSON 契约:
    ```json
    {"chunk_id":"...","translations":[{"segment_id":"...","translated_text":"..."}],"issues":[]}
    ```
  - `build_analysis(mode, chapter_index | chapter_text) -> tuple[str, str]`:输出契约 = `ArticleAnalysis.model_json_schema()` 对应 JSON(字段名与 Task 2 一致)。
  - `build_context_summary(prev_chunk_text, prev_translation) -> tuple[str, str]`(输出纯文本摘要 ≤N 字)。
  - `build_check(source, translation, terminology) -> tuple[str, str]`(输出 JSON issues 列表,字段:node_id/type/source/current/suggestion/severity)。
- `TranslationContext(BaseModel)`(放本文件或 models/translation.py):`article_summary/chapter_title/chapter_summary/previous_context/terminology: list[TerminologyEntry]/style: str`。

- [ ] **Step 1: 失败测试**:system 含全部 15 条规则(逐字断言第 1 条与第 15 条)与占位符警告;user 含每个 segment_id、术语对、JSON 契约关键字 `"segment_id"`;四种风格切换改变 system;analysis prompt 的 JSON 字段含 `article_title/terminology`。
- [ ] **Step 2: FAIL → 实现(纯字符串组装,无 IO)→ PASS → commit** `feat: prompt manager with spec translation rules`。

### Task 11: Provider 基类 + Mock Provider + 错误分类

**Files:**
- Create: `src/tech_article_translator/providers/base.py`、`providers/mock_provider.py`
- Modify: `core/exceptions.py`(`ProviderError(TranslationAppError)` 含 `kind: ProviderErrorKind`、`retry_after: float | None`);`core/config.py` 加 `ProviderConfig(BaseModel)`:`name/api_base: str|None/api_key: str|None/model/max_output_tokens=8192/timeout=120.0/max_retries=3/concurrency=1/extra_params: dict = {}`,api_key 可从环境变量 `TAT_{NAME}_API_KEY` 解析(类方法 `from_env`)。
- Test: `tests/unit/providers/test_base.py`、`test_mock_provider.py`

**Interfaces:**
- `class BaseLLMProvider(ABC):`  - `name: str`;`def __init__(self, config: ProviderConfig)`
  - `async def complete(self, system: str, user: str, *, json_mode: bool = True) -> str`(抽象)
  - `async def translate(...) / analyze_article(...) / summarize_context(...) / check_translation(...) -> str`(抽象;入参为 PromptManager 产出的 (system,user),返回原始文本——语义组装在引擎层)
  - `def estimate_tokens(self, text: str) -> int`(默认 TokenEstimator)
- `class MockProvider(BaseLLMProvider):`:确定性翻译——对 user prompt 中的 JSON segment 列表解析,每个 text 输出 `"【MOCK】" + 小词典词级替换(如 the→该, cache→缓存)+ 保留占位符与其余原文`;analysis 返回合法 ArticleAnalysis JSON。**仅测试与 `--mock` 用;输出带【MOCK】前缀自我标识。**

- [ ] **Step 1: 失败测试**:BaseLLMProvider 不能实例化;四个抽象方法调用抛 NotImplementedError;MockProvider 对两 segment 请求返回合法 JSON、两个 segment_id 齐全、`【MOCK】` 前缀、占位符原样;`ProviderConfig.from_env("openai")` 读 `TAT_OPENAI_API_KEY`(monkeypatch env)。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: provider base, error taxonomy, mock provider`。

### Task 12: OpenAI Provider

**Files:**
- Create: `src/tech_article_translator/providers/openai_provider.py`
- Test: `tests/unit/providers/test_openai_provider.py`(respx 拦截 httpx),`tests/live/test_openai_live.py`(`@pytest.mark.live`)

**Interfaces:**
- `class OpenAIProvider(BaseLLMProvider):`:`__init__` 建 `openai.AsyncOpenAI(base_url=config.api_base or None, api_key=..., timeout=..., max_retries=0)`(SDK 层不重试,重试统一在引擎);`complete()` 调 `chat.completions.create(model, messages, response_format={"type":"json_object"} if json_mode else NOT_GIVEN, max_tokens, **extra_params)`。异常映射:`AuthenticationError→AUTH`、`RateLimitError→RATE_LIMIT(解析 Retry-After 秒)`、`BadRequestError` 含 "context"/"token" 字样→CONTEXT_OVERFLOW、`APITimeoutError→TIMEOUT`、`APIConnectionError→NETWORK`、其余→UNKNOWN;`choices[0].finish_reason == "length"→OUTPUT_TRUNCATED`。

- [ ] **Step 1: 失败测试**(respx):成功 JSON 返回原文;401→kind=AUTH;429+头 `retry-after: 7`→kind=RATE_LIMIT 且 retry_after==7;响应 `finish_reason:"length"`→OUTPUT_TRUNCATED;超时(respx `pass_through` 不可用时用 `httpx.MockTransport` 直接注入)→TIMEOUT。
- [ ] **Step 2: FAIL → 实现 → PASS。**
- [ ] **Step 3: live 测试**:环境变量齐全时真调 `gpt-4o-mini`(或用户配置模型)返回非空 JSON;默认 skip;禁用断网伪装。
- [ ] **Step 4: commit** `feat: openai provider with typed error mapping`。

### Task 13: 响应解析与修复

**Files:**
- Create: `src/tech_article_translator/translation/response_parser.py`
- Test: `tests/unit/translation/test_response_parser.py`

**Interfaces:**
- `def parse_json_payload(raw: str) -> dict`:修复阶梯:①`json.loads` ②剥 ```/```json 围栏 ③截取首个 `{` 至末个 `}` ④去尾逗号;全失败抛 `ProviderError(INVALID_RESPONSE)`。
- `def parse_translation_response(raw: str, chunk: TranslationChunk) -> ChunkTranslationResult`:校验 `chunk_id` 一致(不一致记 issue 不致命)、`translations` 覆盖 chunk 全部 segment_id(缺失→issue "missing_segment:"+id;多余→issue "unknown_segment:"+id 并忽略)、`translated_text` 非空;**不篡改数据**:缺失即如实记录,由引擎决定重试。

- [ ] **Step 1: 失败测试**:合法 JSON 直过;围栏包裹修复;前后杂文字修复;尾逗号修复;两处语法错误→INVALID_RESPONSE;缺 1 segment→issues 含 missing_segment 且 translations 数如实;多 segment→ignored;chunk_id 不符→issue。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: response parser with bounded repair`。

### Task 14: 全文分析器

**Files:**
- Create: `src/tech_article_translator/translation/analyzer.py`
- Test: `tests/unit/translation/test_analyzer.py`

**Interfaces:**
- `class ArticleAnalyzer: def __init__(self, provider: BaseLLMProvider, estimator: TokenEstimator, chapter_batch_tokens: int = 12000); async def analyze(self, doc: ParsedDocument) -> ArticleAnalysis`。短文(全文 est ≤ chapter_batch_tokens)单次调用;长文:按章节组批(≤batch)并发调 `analyze_article`(asyncio.Semaphore(provider.config.concurrency)),产出各章 ChapterAnalysis,再单次 merge 调用生成全局 summary + 合并术语(去重,同 source 不同 target 保留并记入 issues)。所有响应经 `parse_json_payload` + `ArticleAnalysis.model_validate`;失败抛错,不编造。
- Consumes: Tasks 3/10/11/13。

- [ ] **Step 1: 失败测试**(FakeProvider 记录调用序列):短文 1 次调用;构造 >batch 长文 → ≥2 章节批 + 1 次 merge;merge 输入包含各章摘要;术语去重;坏 JSON→抛 INVALID_RESPONSE;并发受 semaphore 限制(记录最大并发 ≤ 配置)。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: chapter-batched article analyzer`。

### Task 15: 术语管理器

**Files:**
- Create: `src/tech_article_translator/translation/terminology_manager.py`
- Test: `tests/unit/translation/test_terminology_manager.py`

**Interfaces:**
- `class TerminologyManager:`  - `add(entry) / update(entry_id, **) / remove(entry_id) / list_entries(scope=None)`
  - `import_csv(path: Path) -> int`、`export_csv(path: Path, scope=None) -> int`(列:`source_term,target_term,scope,domain,description,priority,enabled`)
  - `detect_conflicts() -> list[tuple[TerminologyEntry, TerminologyEntry]]`(同 scope 同 source 不同 target)
  - `select_for_text(text: str) -> list[TerminologyEntry]`:全库中 source_term 在文本中出现者(大小写不敏感、整词/短语匹配);优先级排序:article > domain > global(同层按 priority desc、term 长度 desc);`snapshot_for_chunk(chunk) = select_for_text(chunk.source_text)`。
- 纯内存实现(SQLite 持久化 Phase 2)。

- [ ] **Step 1: 失败测试**:select 只命中出现的术语("Cache" 命中、"Garbage Collection" 文本含则命中,未出现不进);article 覆盖 global(同 source 取 article);disabled 不选;冲突检测;CSV 导出→清空→导入 round-trip 数量与内容一致。
- [ ] **Step 2: FAIL → 实现 → PASS → commit** `feat: terminology manager with scopes and csv`。

### Task 16: 翻译引擎(编排)

**Files:**
- Create: `src/tech_article_translator/translation/translation_engine.py`
- Modify: `core/config.py` 加 `EngineConfig(BaseModel)`:`style="professional"`、`max_attempts=3`、`retry_backoff_base=2.0`、`custom_prompt: str|None=None`。
- Test: `tests/unit/translation/test_translation_engine.py`、`tests/integration/test_engine_fixture.py`

**Interfaces:**
- `@dataclass ChunkOutcome: chunk_id/status/attempts:int/issues:list[str]`
- `@dataclass EngineResult: outcomes: list[ChunkOutcome]; completed_nodes:int; failed_nodes:int`
- `class TranslationEngine: def __init__(self, provider, terminology: TerminologyManager, chunk_config: ChunkConfig, engine_config: EngineConfig); async def translate_document(self, doc: ParsedDocument, analysis: ArticleAnalysis) -> EngineResult`。流程:chunker 分段 → 逐 chunk 顺序:TerminologyManager.snapshot → PromptManager.build_translation(context=全文摘要+章节+前文尾部)→ provider.translate → parse_translation_response → 对每 segment `InlineProtector.restore`(任一 segment 不 ok → 该次尝试失败)→ 表格/列表/引用 codec.rebuild 写回 `node.translated_content`(段落/标题直接写)→ status=completed;失败按 ProviderError 策略重试:RATE_LIMIT→`asyncio.sleep(retry_after or backoff)`;NETWORK/TIMEOUT/INVALID_RESPONSE/OUTPUT_TRUNCATED→指数退避,OUTPUT_TRUNCATED 第二次起标记失败并记 issue;AUTH/CONTEXT_OVERFLOW→立即中止整个文档(后者记 issue 待 Phase 2 再分段);超 max_attempts→chunk FAILED 继续下一 chunk;前文上下文取上一成功 chunk 译文尾部(≤context_summary_chars)。**绝不覆盖 `is_manually_edited` 节点。**
- Consumes: Tasks 4/5/6/7/9/10/11/13/15。

- [ ] **Step 1: 失败测试**(MockProvider):`sample_article.md` 端到端:全部可译节点 completed;然后 `reassemble(doc)` 断言需求 19.1 验收:图片节点数量/顺序/URL 逐项相等、代码块与公式逐字节相等、链接目标相等、标题层级序列相等、表格行列数相等、节点顺序不变。
- [ ] **Step 2: 失败测试**(坏 Provider 注入):某 chunk 永远返回坏 JSON → 该 chunk FAILED、其余 chunk 照常完成、outcome.issues 记录;RATE_LIMIT FakeProvider → 验证 sleep 被调用(monkeypatch asyncio.sleep);AUTH → 整体中止且已完成结果保留。
- [ ] **Step 3: FAIL → 实现 → PASS → commit** `feat: translation engine orchestrating protection and retry`。

### Task 17: 导出器 + CLI + 端到端验收

**Files:**
- Create: `src/tech_article_translator/export/__init__.py`、`export/markdown_exporter.py`、`export/report_generator.py`;改写 `src/tech_article_translator/main.py`、`__main__.py`
- Test: `tests/unit/export/test_markdown_exporter.py`、`tests/acceptance/test_cli_e2e.py`

**Interfaces:**
- `class MarkdownExporter: def export(self, doc: ParsedDocument, out_dir: Path) -> ExportResult`:写 `article.zh-CN.md`(reassemble 结果;未翻译节点保留英文原文)+ `translation-report.json`(节点总数/已译/失败/跳过、每 chunk issues、使用的术语快照);返回 `ExportResult(md_path, report_path, stats)`。校验失败(结构断言不通过)→ report 中 `integrity: "failed"` 且不产出"看似完整"的静默结果。
- `class ReportGenerator: def generate(doc, outcomes, terminology_used) -> dict`(被 exporter 用)。
- `main.py`:`argparse` 子命令:
  - `translate INPUT [-o OUTDIR] [--provider {openai,mock}] [--style ...] [--custom-prompt FILE] [--target-tokens N] [--max-concurrency N] [--mock]`:组装 pipeline(含 analyzer),打印进度摘要;
  - `inspect INPUT [--tree]`:打印节点树(node_id/type/chapter/status/首行预览),调试用。
- `__main__.py` → `main()`。

- [ ] **Step 1: 失败测试**(exporter):导出目录产物齐全;未翻译节点原样出现在输出 md;report stats 与 doc 状态一致;integrity 标志正确。
- [ ] **Step 2: 失败测试**(CLI e2e,`--mock`):调 `main(["translate", fixture, "-o", tmpdir, "--mock"])` → 退出码 0、md/report 存在、19.1 验收断言复跑通过;`inspect --tree` 输出含 `n0001`。
- [ ] **Step 3: 长文章测试**(测试内生成 30000 词,不进 git):`translate --mock` 完成、chunk 数 ≥10、节点覆盖无缺失无重复、总耗时内完成(无网络依赖)。
- [ ] **Step 4: FAIL → 实现 → PASS → `uv run pytest -v` 全绿(不含 live)→ commit** `feat: markdown exporter and cli with e2e acceptance tests`。

---

## Phase 1 完成标准(需求 19.1 + Phase 1 清单)

- `uv run python -m tech_article_translator translate tests/fixtures/sample_article.md -o data/exports/demo --mock` 产出结构完整的中文(带【MOCK】标记)Markdown + report。
- `uv run pytest -m "not live"` 全绿;`uv run pytest -m live` 在配置真实 Key 后可跑通。
- 所有受保护结构在验收测试中逐字节/逐项一致。

## Self-Review 记录

- 规格覆盖:Phase 1 范围内 5.1-5.3(T3/4/5/6/7)、六/6.1-6.3(T14)、七/7.1-7.4(T9)、八(T15)、9.1-9.6(T10/11/12/13/16)、16.1 单文件导出(T17)、19.1 验收(T16/17)、30k 词长文(T17 Step 3)。HTML/URL 输入、DeepSeek/GLM、图片下载、ZIP、SQLite、UI、语义检查按路线图属 Phase 2-5,不在本计划。
- 类型一致性:segment_id 格式(`#r r c`/`#s i`/`#it`)在 T5/T6/T9 定义、T13/T16 消费;`ParsedDocument.top_level_nodes` 在 T2 定义、T7/T9 消费;`ProviderError.kind` T11 定义、T12/T16 消费。
- 比例:计划行数约为规格 60%,以签名与断言为主,未抄写实现体。
