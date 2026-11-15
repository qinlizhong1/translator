# TechArticleTranslator 中文机翻文章智能润色实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 TechArticleTranslator 上新增"中文机翻文章润色"模式:输入机翻中文 → 全文分析 → 段落级润色(带章节上下文) → 三层 SemanticGuard 保护 → 双栏对照编辑 → 导出自然流畅的中文技术文章。

**Architecture:** 复用 60% 现有基础设施(MarkdownParser/InlineProtector/Provider/SQLite/Exporter),新增 40% 润色专属模块。核心区别:润色引擎需要**更重的上下文注入**(章节级而非前文摘要)和**三层技术准确性保护**(确定性/AI/人工)。段落结构默认硬约束:段落数/顺序/章节不可变。

**Tech Stack:** 沿用,无新依赖。

**Spec:** `需求_1.txt`

## Global Constraints

- **现有翻译功能零破坏**:不改 TranslationEngine/PromptManager/Chunker 中的已有逻辑;润色用独立类。
- **段落结构硬约束**:润色前后段落数/顺序/章节结构必须一致;违反即自动拒绝该段润色结果,保留原文。
- **三层 SemanticGuard 任何层不静默通过**:
  - L1(确定性)不通过 → 拒绝该段,保留原文,记录 issue
  - L2(AI)不通过 → 标记 issue,用户决定接受/拒绝
  - L3(待确认) → 进队列,编辑页显示,用户逐条确认
- **人工编辑不可覆盖**:is_manually_edited 的段落不会被自动润色修改(复用现有机制)。
- **润色 ≠ 改写**:所有强度等级均不得降低技术准确性要求。
- 全部 TDD;Mock Provider 输出带【POLISH】标记;live 测试默认跳过。

## 核心设计决策

### D1 三层 SemanticGuard

| 层 | 机制 | 触发时机 | 不通过处理 | 成本 |
|---|---|---|---|---|
| **L1 确定性** | 纯代码比对(见下) | 每段润色结果写回前 | **拒绝该段,保留原文** | ¥0 |
| **L2 AI 语义** | LLM 检查技术含义偏移 | 可选(`--semantic` 或 UI 按钮) | 标记 issue,用户决定 | ~¥0.1-0.3/篇 |
| **L3 人工确认** | 编辑页逐条审查 | L1/L2 标记的疑似问题 | 用户 accept/reject | 人工 |

**L1 确定性检查清单(零成本,每段必检):**

| 检查项 | 方法 | 违反后果 |
|---|---|---|
| 段落数量不变 | 计数比对 | 整 chunk 拒绝 |
| 数字提取与比对 | 正则提取所有数字(整数/小数/百分比/版本号),集合+频次比对 | 该段拒绝 |
| 单位保留 | 提取所有单位(ms/s/GB/MB/MHz/%),集合比对 | 该段拒绝 |
| 否定词计数 | "不/无/没有/非/未/别/勿/防止/避免" 计数不减 | 该段拒绝 |
| 条件词保留 | "仅当/除非/必须/只有…才" 计数不减 | 该段拒绝 |
| 因果方向 | "因为…所以/导致/由于" 出现时方向不变(简化:因果连接词数量不减) | 该段拒绝 |
| 量词不变 | "所有/全部/每个/部分/通常/可能/有时" 逐类计数 | 该段拒绝 |
| 代码/公式/链接 | 逐字节比对(复用现有 QualityChecker) | 该段拒绝 |
| 术语保留 | 术语表中的目标术语在润色后不消失 | 标记 issue |

### D2 段落结构保护

- 润色前:解析 Markdown AST → 顶层节点列表(段落数 = N)
- 润色后:重新解析 → 顶层节点数必须 = N;章节序列(heading levels)必须一致
- 违反 → L1 拒绝,chunk 内所有段落保留原文
- 双栏编辑:段落 1:1 对应,支持逐段 diff 高亮

### D3 润色上下文注入(比翻译更重)

每个 chunk 的润色 Prompt 携带:
- 全文摘要(润色方向:文章主题/目标风格)
- 当前章节标题 + 章节摘要
- **前一章节最后一段**(跨章节衔接)
- **前一段(原文)+ 前一段(润色后)** ← 与翻译不同:润色需要看到"润色后的前文"以保证风格统一
- **后一段(原文)** ← 让模型知道"接下来要讲什么",避免过渡句与后文冲突
- 全局术语表

### D4 润色强度等级

| 等级 | Prompt 变化 | 允许的操作 |
|---|---|---|
| 轻度 | "主要修改明显语病" | 词语替换/语序微调 |
| 标准(默认) | "优化句子表达和段落衔接" | 句子重写/过渡句优化/消除翻译腔 |
| 深度 | "充分优化句子结构和表达顺序" | 复杂句拆分/长句重组/风格统一 |

所有等级共享:L1 硬校验 + 段落结构保护 + 术语保护。

---

# 任务分解

### T1: 微迁移 v003(task_type 列 + 润色配置键)

**Files:** `storage/migrations/v003_polishing.py`;Test `tests/unit/storage/test_polishing_migration.py`

**Interfaces:**
- `ALTER TABLE translation_tasks ADD COLUMN task_type TEXT DEFAULT 'translation'`(值: translation | polishing)
- `ALTER TABLE translation_tasks ADD COLUMN polishing_level TEXT`(light/standard/deep)
- 润色 issue 存 `app_settings` 键 `polish_issues:{article_id}`(JSON)
- 润色结果存现有 `document_nodes.translated_content`
- 不建新表,复用全部现有基础设施(checkpoint/resume/history/editor)

- [ ] RED:v3 迁移后 task_type 列存在;v2→v3 数据保留;幂等。
- [ ] GREEN → commit `feat: polishing micro-migration v003`。

### T2: SemanticGuard L1(确定性技术保护)

**Files:** `polishing/semantic_guard.py`;Test `tests/unit/polishing/test_semantic_guard.py`

**Interfaces:**
- `@dataclass GuardResult: passed: bool, violations: list[GuardViolation]`
- `@dataclass GuardViolation: check: str, detail: str, original: str, polished: str`
- `class SemanticGuardL1:`  - `check(original_text: str, polished_text: str, terminology: list[TerminologyEntry]) -> GuardResult`
  - 内部检查器:`_check_numbers / _check_units / _check_negation / _check_conditions / _check_causality / _check_quantifiers / _check_terms`
  - 每个检查器返回 `list[GuardViolation]`(空 = 通过)

- [ ] RED→GREEN 测试:数字不变/数字改变被拒/单位保留/否定词消失被拒/条件词消失被拒/量词改变被拒/术语消失标记/完全相同的文本通过/仅语序调整(数字不变)通过。
- [ ] commit `feat: semantic guard l1 deterministic checks`。

### T3: 段落结构保护

**Files:** `polishing/structure_guard.py`;Test `tests/unit/polishing/test_structure_guard.py`

**Interfaces:**
- `class StructureGuard:`  - `check(original_doc: ParsedDocument, polished_doc: ParsedDocument) -> GuardResult`
  - 校验:顶层节点数一致、节点类型序列一致、heading 层级序列一致、heading 文本不变(标题不可润色掉内容)

- [ ] RED→GREEN:同文档通过/删段被拒/加段被拒/heading 层级变化被拒/段落文字变化(结构不变)通过。
- [ ] commit `feat: paragraph structure guard`。

### T4: 润色 Prompt 体系

**Files:** `polishing/__init__.py`、`polishing/polishing_prompt.py`;Test `tests/unit/polishing/test_polishing_prompt.py`

**Interfaces:**
- `POLISHING_RULES: str` = 需求_1.txt 第六节的完整 Prompt(逐字,三大优先级 + 禁止事项)
- `POLISH_LEVELS = {"light": "轻度…", "standard": "标准…", "deep": "深度…"}`
- `class PolishingPromptManager:`  - `build_polish_prompt(chunks_text: str, context: PolishContext, level: str) -> tuple[str, str]`
  - `PolishContext(BaseModel)`: article_summary / chapter_title / chapter_summary / prev_chapter_tail / prev_paragraph_original / prev_paragraph_polished / next_paragraph_original / terminology / style

- [ ] RED→GREEN:Prompt 含 POLISHING_RULES 逐字/三个等级切换/上下文字段齐全/JSON 契约。
- [ ] commit `feat: polishing prompt system`。

### T5: 中文文章分析器(检测翻译腔 + 建上下文)

**Files:** `polishing/article_analyzer.py`;Test `tests/unit/polishing/test_article_analyzer.py`

**Interfaces:**
- `class PolishingArticleAnalyzer:`  - `async def analyze(self, doc: ParsedDocument) -> PolishAnalysis`
- `@dataclass PolishAnalysis: article_summary / domain / chapters: list[ChapterSummary] / terminology_suggestions / style_issues: list[str] / protected_facts: list[str]`
- 走 provider.analyze_article(复用);style_issues 由确定性检测:重复词/长句/被动句("被"字句密度)/连接词密度

- [ ] RED→GREEN:短文单次分析/长文章节分批/Mock Provider 兼容。
- [ ] commit `feat: polishing article analyzer`。

### T6: PolishingEngine 核心(编排)

**Files:** `polishing/polishing_engine.py`;Test `tests/unit/polishing/test_polishing_engine.py` + `tests/integration/test_polishing_engine_e2e.py`

**Interfaces:**
- `class PolishingEngine(provider, terminology, chunk_config, polishing_config):`
- `async def polish_document(doc, analysis, on_chunk_done=None) -> PolishResult`
- 流程:复用 Chunker 分段 → 逐 chunk:构建 PolishContext(D3 重上下文)→ Prompt → provider → 响应解析 → **SemanticGuardL1.check** → **StructureGuard.check** → 通过:写回节点/失败:保留原文+记录 issue → 下一 chunk
- `@dataclass PolishResult: outcomes / polished_nodes / failed_nodes / issues / aborted_reason`

- [ ] RED→GREEN:Mock Provider 端到端(fixture 文章);L1 拒绝场景(数字改变→保留原文);结构拒绝场景;全部通过场景。
- [ ] commit `feat: polishing engine with semantic and structure guards`。

### T7: PolishingTaskManager(持久化 + 断点续传)

**Files:** `polishing/polishing_task_manager.py`;Test `tests/unit/polishing/test_polishing_task_manager.py`

**Interfaces:**
- 复用 TranslationTaskManager 的设计模式(on_chunk_done 即时落盘/断点续传/取消)
- `class PolishingTaskManager(provider, db, ...):`  - `async def start_polish(article, doc, analysis, level, ...) -> PolishResult`
  - `async def resume_polish(article_id, ...) -> PolishResult`
- 存 polishing_tasks + polishing_chunks + polishing_issues

- [ ] RED→GREEN:全流程持久化/逐 chunk 即时落盘/失败 chunk 恢复/暂停保留成果。
- [ ] commit `feat: polishing task manager with persistence`。

### T8: CLI `polish` 命令 + AppService 润色门面

**Files:** `main.py`(polish 子命令)、`ui/services/app_service.py`;Test `tests/acceptance/test_polish_cli.py`

**Interfaces:**
- `tat polish INPUT [-o OUT] [--level light|standard|deep] [--provider X] [--reference EN_FILE] [--semantic] [--resume]`
- AppService:`start_polishing / resume_polishing / list_polishing_tasks / load_polish_rows / save_polish_edit`

- [ ] RED→GREEN:CLI mock 全流程/断点续传/--level 切换。
- [ ] commit `feat: polish cli command and service`。

### T9: GUI 润色模式 + 双栏对照编辑

**Files:** `ui/pages/polish_page.py`(新建翻译页新增"润色"tab或模式切换)、`ui/pages/polish_editor_page.py`;Test

**Interfaces:**
- 新建翻译页:新增模式切换(翻译/润色);润色模式 = 选中文文件 + 可选英文原文 + 润色强度
- 润色编辑页:左=机翻原文 / 右=润色结果;段落 1:1;高亮差异段;L1/L2 issue 展示;单段重新润色;恢复原文;锁定确认段

- [ ] RED→GREEN:模式切换/润色启动/编辑页渲染/保存修改。
- [ ] commit `feat: gui polishing mode and dual-column editor`。

### T10: SemanticGuard L2(AI 语义检查)+ 质量报告

**Files:** `polishing/semantic_guard.py`(L2 扩展)、`polishing/polishing_quality.py`;Test

**Interfaces:**
- `class SemanticGuardL2:`  - `async def check(original, polished, terminology) -> list[SemanticIssue]`
- `class PolishingQualityChecker:`  - 多维度评分:技术准确性/完整性/顺序/连贯/自然度/术语/结构(复用 Phase 4 模式)
  - `check(doc_original, doc_polished, guard_results) -> QualityReport`

- [ ] RED→GREEN:L2 检测技术偏移/质量评分维度/报告输出。
- [ ] commit `feat: semantic guard l2 and polishing quality report`。

### T11: 验收测试 + 文档

**Files:** `tests/acceptance/test_polish_e2e.py`、README 更新

**场景(mock provider):** 需求_1.txt 第十四节 12 个案例

- [ ] 全量测试绿;README 更新;commit `feat: polishing acceptance and docs`。

---

## 复用清单

| 现有模块 | 润色中的角色 |
|---|---|
| MarkdownParser | 解析机翻中文文章(同一入口) |
| InlineProtector | 保护代码/公式/链接(润色同样不能碰) |
| Chunker.build_chunks_for_nodes | 分段骨架(复用,上下文注入策略不同) |
| Provider factory + RateLimiter + RetryPolicy | LLM 调用层完全复用 |
| SQLite + PRAGMA user_version | 框架复用,v003 增表 |
| TranslationTaskManager 设计模式 | PolishingTaskManager 照此模式实现 |
| EditorPage 双栏 UI 骨架 | 润色编辑页参考此结构 |
| MarkdownExporter + QualityChecker | 导出与结构校验复用 |
| TerminologyManager + CSV | 术语管理复用 |

## Self-Review

- 需求覆盖:二(双模式)、四(引擎+4.1-4.5)、五(SemanticGuard 三层)、六(Prompt)、七(长文流水线)、八(结构保护)、九(强度/风格/原文参考)、十(质量检查)、十一(双栏编辑)、十二(数据模型)、十三(异常)、十四(验收)。
- L1 检查器与段落结构保护互相强化:段落数不变使 L1 数字/术语比对更可靠。
- 润色上下文(D3)比翻译更重:前段润色后文本 + 后段原文,保证风格统一且不与后文冲突。
