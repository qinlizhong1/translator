# 全文深度润色(方案 A)Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增"全文深度润色"模式——按 H2 章节 + token 预算切批,整批一次调用让模型自由重写(可合并/拆分段落),用事后校验代替事前约束,校验失败回退现有逐段引擎。

**Architecture:** 三个新模块(fulltext_batcher / fulltext_guard / fulltext_engine)复用现有 PolishResult、SemanticGuardL1、InlineProtector、PolishingEngine(经提取的 polish_nodes 作回退路径)。批次内"活节点"(heading+paragraph)送模型重写,其余节点(代码/公式/表格/列表/图片等)替换为 ⟦Bn⟧ 块占位符字节透传;行内敏感元素经 InlineProtector 换 ⟦Pn⟧。校验通过后按相似度对齐把结果嫁接回原节点(节点数不变,被合并段落的 translated_content 置空串),per-node on_chunk_done 持久化路径完全复用。

**Tech Stack:** Python 3.12 / asyncio / markdown-it / difflib(对齐) / 复用现有 provider 抽象。

**Spec:** 本计划的规格来源是 2026-11-16/17 会话中与用户确认的方案分析(非文件);润色领域规则见 `需求_1.txt`。关键设计决定(用户已确认理解):

1. **事前约束 → 事后校验**:标题层级序列不变、⟦Bn⟧ 占位符字节一致、章级长度比 0.5–2.0、数字/单位集合不变(复用 L1)。
2. **失败处置链**:校验失败 → 带错误反馈重试 1 次 → 仍失败该批回退逐段引擎(保底不劣于现状)。
3. **节点数恒定**:合并段落时被吸收节点 translated_content=""(需修 exporter 的 truthiness 回退);拆分时单节点内容含多段。
4. **含人工编辑节点的批次整体跳过**(不改写、不出错,记 skipped outcome)。
5. 默认模式改为 fulltext(UI + CLI),逐段模式保留可选。

## Global Constraints

- `translation/prompt_manager.py` 的 TRANSLATION_RULES 与 `polishing/polishing_prompt.py` 的 POLISHING_RULES/POLISH_LEVELS **逐字不动**——全文模式规则写成独立常量。
- 人工修改节点(`is_manually_edited`)永不被引擎覆盖。
- Mock Provider 输出必须带【MOCK】前缀;live 测试 `@pytest.mark.live` 默认剔除。
- UI 可见文案中文;标识符/日志/commit 英文;conventional commits。
- aiosqlite 单事件循环不变量:本特性**不新增** DB 访问路径,全部走 PolishingTaskManager 现有持久化。
- 用户可见错误信息中文。

## Review Focus

计划内测试未覆盖、最可能咬人的五类输入/失败模式:

1. **模型输出丢失/改写 ⟦Bn⟧ 占位符**(代码块被翻译)→ guard 拒绝 → 重试 → 回退。guard 测试只测"整块缺失",需补"占位符顺序被打乱"用例(Task 4)。
2. **模型合并段落后内容长度异常膨胀**(幻觉扩写)→ 章级 2.0 上限拦截。Task 4 补膨胀用例。
3. **续传:批次半途崩溃后 resume 重跑该批,已完成节点不被二次处理**。Task 8 补 resume-skip 用例。
4. **空串 translated_content 在导出/编辑页的连锁反应**(Task 1 修 exporter,编辑页显示空段落是已接受行为)。
5. **无标题文章**(纯段落,无 H1/H2)→ 单批全文,不崩溃。Task 2 补用例。

---

### Task 1: 修 exporter 空串语义(合并段落的前置条件)

**Files:**
- Modify: `src/tech_article_translator/export/markdown_exporter.py:170`
- Test: `tests/unit/export/test_full_export.py`(扩展)

**Interfaces:**
- Produces: `translated_content=""` 的节点导出为空(不再回退 `node.raw`)。`None` 仍回退原文(未翻译节点语义不变)。

- [ ] **Step 1: 写失败测试**

```python
def test_empty_translated_content_renders_empty_not_raw():
    # 构造 doc:heading + 两个 paragraph,第二个 translated_content=""
    # 导出后:第一段有译文,第二段内容不出现原文文本,且不出现重复
```

- [ ] **Step 2: 运行确认失败**

Run: `uv run pytest tests/unit/export/test_full_export.py -q`
Expected: FAIL——空串走了 `or node.raw` 回退,原文泄漏。

- [ ] **Step 3: 修改 line 170**

`content = node.translated_content or node.raw` → `content = node.translated_content if node.translated_content is not None else node.raw`

- [ ] **Step 4: 运行确认通过 + 全量回归**

Run: `uv run pytest tests/unit/export/ -q && uv run pytest -q`
Expected: PASS;全量 517+ 全绿(现有测试无空串场景,不应有回归)。

- [ ] **Step 5: Commit**

`fix: empty translated_content exports as empty instead of falling back to raw`

---

### Task 2: fulltext_batcher — 批次切分

**Files:**
- Create: `src/tech_article_translator/polishing/fulltext_batcher.py`
- Test: `tests/unit/polishing/test_fulltext_batcher.py`

**Interfaces:**
- Consumes: `DocumentNode`(node_type/raw/is_translatable)、`TokenEstimator`(`estimate(text) -> int`,现有 `providers/tokens.py`)。
- Produces:

```python
@dataclass
class FulltextBatch:
    nodes: list[DocumentNode]  # 连续 top-level 节点,含受保护节点

def build_batches(
    nodes: list[DocumentNode],  # doc.top_level_nodes
    estimator: TokenEstimator,
    max_tokens: int = 4000,
) -> list[FulltextBatch]
```

切批规则:H1/H2 标题节点开启新批;当前批累计 token 超 `max_tokens` 时在下一个节点前断批;无任何标题的文档 → 单批。

- [ ] **Step 1: 写失败测试**(四个用例)
  - `test_h2_starts_new_batch`:两个 H2 节 → 两批
  - `test_oversize_batch_splits_at_budget`:单 H2 下 >max_tokens 的段落序列断成多批
  - `test_no_headings_single_batch`:纯段落数 → 1 批
  - `test_batches_cover_all_nodes_in_order`:批连接 = 输入序列(互斥覆盖)

- [ ] **Step 2: 运行确认失败**(ImportError: build_batches 不存在)

Run: `uv run pytest tests/unit/polishing/test_fulltext_batcher.py -q`

- [ ] **Step 3: 实现 build_batches**

遍历节点累计 token(只对节点 raw 估算);`node_type == HEADING and meta["level"] <= 2` → 先结算当前批再开新批;累计额超限 → 结算断批。

- [ ] **Step 4: 运行确认通过**

- [ ] **Step 5: Commit** — `feat: fulltext polish batching by heading boundaries and token budget`

---

### Task 3: fulltext_batcher — 批输入构建(块占位符 + 行内保护)

**Files:**
- Modify: `src/tech_article_translator/polishing/fulltext_batcher.py`
- Test: `tests/unit/polishing/test_fulltext_batcher.py`(扩展)

**Interfaces:**
- Consumes: `InlineProtector.protect(text) -> ProtectedInline`(含 `.protected_text`/`.placeholders` 字段——以 `translation/chunker.py` 现有用法为准)。
- Produces:

```python
@dataclass
class BatchInput:
    text: str                            # 送模型的完整 markdown
    live_nodes: list[DocumentNode]       # heading + paragraph(可重写)
    block_map: dict[str, str]            # "⟦B1⟧" -> 受保护节点原始 raw

def build_batch_input(batch: FulltextBatch, protector: InlineProtector) -> BatchInput
```

规则:heading/paragraph 节点原文照排;其余**可翻译性无关**的全部节点(list/table/code_block/math_block/mermaid/html_block/image/blockquote/footnote_def/frontmatter…)替换为独占一行的 `⟦Bn⟧`(n 按 1 递增)。整段 text 最后过一次 `protector.protect`(行内 code/公式/URL → ⟦Pn⟧,map 由调用方从 ProtectedInline 取)。纯英文/超短(<5 字符非 heading)活节点跳过不送(与逐段引擎一致),留在原地由 graft 原样保留。

- [ ] **Step 1: 写失败测试**(五个用例)
  - `test_protected_nodes_replaced_by_block_placeholders`:code_block/list/image → `⟦B1⟧`/`⟦B2⟧`/`⟦B3⟧` 独占行,顺序保持
  - `test_live_nodes_kept_verbatim`:paragraph 文字出现在 text 中
  - `test_inline_code_protected`:行内 `` `code` `` 变 ⟦Pn⟧
  - `test_english_fragment_nodes_excluded_from_input`:纯英文段落不出现在 text,仍在 live_nodes 外保留
  - `test_block_map_roundtrip`:block_map 键与 text 中占位符一一对应

- [ ] **Step 2: 运行确认失败** → **Step 3: 实现** → **Step 4: 确认通过**

- [ ] **Step 5: Commit** — `feat: batch input builder with block placeholders and inline protection`

---

### Task 4: fulltext_guard — 事后校验器

**Files:**
- Create: `src/tech_article_translator/polishing/fulltext_guard.py`
- Test: `tests/unit/polishing/test_fulltext_guard.py`

**Interfaces:**
- Consumes: `SemanticGuardL1.check(original, polished, terminology) -> GuardResult`、`GuardResult`/`GuardViolation`(polishing/semantic_guard.py)。
- Produces:

```python
class FulltextGuard:
    def validate(
        self, model_input: str, model_output: str,
        terminology: list[TerminologyEntry] = (),
    ) -> GuardResult
```

校验项(violation.check 命名):`block_placeholder`(⟦Bn⟧ 集合与顺序完全一致)、`heading_sequence`(正则 `^#{1,6} ` 提取,层级序列一致;标题文字可变)、`length_ratio`(活文本 0.5–2.0,剥离占位符后比较)、数字/单位(对剥离占位符后的活文本整体调 `SemanticGuardL1`,blocking 语义沿用)。任一 violation → `passed=False`。

- [ ] **Step 1: 写失败测试**(七个用例)
  - `test_passes_on_well_formed_rewrite`(段落合并、标题润色、数字保持 → passed)
  - `test_missing_block_placeholder_rejected`
  - `test_reordered_placeholders_rejected`(Review Focus #1)
  - `test_heading_level_changed_rejected`(H2→H3)
  - `test_heading_count_changed_rejected`(增/删标题)
  - `test_length_inflation_rejected`(输出 3 倍膨胀,Review Focus #2)
  - `test_changed_number_rejected`(L1 复用生效)

- [ ] **Step 2: 运行确认失败** → **Step 3: 实现** → **Step 4: 确认通过**

- [ ] **Step 5: Commit** — `feat: fulltext post-hoc guard (placeholders/headings/ratio/numbers)`

---

### Task 5: 全文润色 prompt

**Files:**
- Modify: `src/tech_article_translator/polishing/polishing_prompt.py`(文件尾部追加)
- Test: `tests/unit/polishing/test_polishing_prompt.py`(扩展)

**Interfaces:**
- Produces: `FULLTEXT_POLISHING_RULES: str` 常量 + `PolishingPromptManager.build_fulltext_prompt(text: str, context: PolishContext, level: str) -> tuple[str, str]`。POLISHING_RULES / POLISH_LEVELS / build_polish_prompt 不动。

FULLTEXT_POLISHING_RULES 要点(新写,不复制旧规则):允许合并/拆分段落、句序重写、跨句重组;硬性要求——每个标题保持 `#` 前缀单行且层级数量不变;`⟦Bn⟧`/`⟦Pn⟧` 标记原样保留不得翻译或改写;知识点顺序不变;数字单位不变;术语表一致。user 消息含 level 文案(复用 POLISH_LEVELS 字符串)、全文摘要、术语表、【待润色全文】、直接输出要求。

- [ ] **Step 1: 写失败测试**(三个用例)
  - `test_fulltext_prompt_contains_placeholder_rules`:system 含 "⟦" 标记保留要求与"合并"授权
  - `test_fulltext_prompt_keeps_level_and_terms`:deep level 文案 + 术语条目出现
  - `test_old_rules_untouched`:POLISHING_RULES 原文与 git HEAD 一致(防回归,逐字比较)

- [ ] **Step 2: 确认失败** → **Step 3: 实现** → **Step 4: 确认通过**

- [ ] **Step 5: Commit** — `feat: fulltext polishing prompt with placeholder/heading constraints`

---

### Task 6: fulltext_batcher — 输出对齐嫁接(graft)

**Files:**
- Modify: `src/tech_article_translator/polishing/fulltext_batcher.py`
- Test: `tests/unit/polishing/test_fulltext_batcher.py`(扩展)

**Interfaces:**
- Produces:

```python
@dataclass
class NodeUpdate:
    node_id: str
    content: str          # 新 translated_content("" = 被合并吸收)
    status: str           # "completed" | "skipped"

def graft_batch_output(
    batch: FulltextBatch,
    batch_input: BatchInput,
    restored_output: str,   # 行内占位符已还原的模型输出
) -> list[NodeUpdate]
```

算法:先把输出切成块序列(标题行 / ⟦Bn⟧ 行 / 空行分段落);⟦Bn⟧ 与标题按序对位(guard 已保证);两个锚点之间的活段落 S1..Sn ↔ O1..Om:n==m 逐一对位;n>m 或 n<m 时用 `difflib.SequenceMatcher` 按归一化文本(去空白/标点)贪心对齐(阈值 0.35):对上的 (Si,Ok) 更新;未对齐的 Ok 并入**最近的前一个**已对齐 Si(拆分);无前驱则并入后继;全部未对齐的 Si 标记 `content=""`(被吸收,即合并)。heading 节点直接更新为输出标题行 + "\n"。被跳过的英文/超短节点(不在输入里的活节点)产出 `status="skipped"`、content 保持 None 语义(不发 update,由 Task 8 处理为 SKIPPED 状态)。

- [ ] **Step 1: 写失败测试**(四个用例)
  - `test_one_to_one_mapping`:3 段 → 3 段,node_id 对应
  - `test_two_sources_merged_into_one`:S1,S2 → O1(O1 相似 S1)→ S1.content=O1,S2.content=""
  - `test_one_source_split_into_two`:S1 → O1,O2 → S1.content=O1+"\n\n"+O2
  - `test_heading_and_placeholder_nodes_untouched_but_updated`:heading 节点拿到新标题;占位符节点**不产生** update(字节透传,raw 不变)

- [ ] **Step 2: 确认失败** → **Step 3: 实现** → **Step 4: 确认通过**

- [ ] **Step 5: Commit** — `feat: similarity-aligned graft of fulltext output onto nodes`

---

### Task 7: PolishingEngine 提取 polish_nodes(回退路径复用)

**Files:**
- Modify: `src/tech_article_translator/polishing/polishing_engine.py`
- Test: `tests/unit/polishing/test_polishing_engine.py`(扩展;现有 128 行测试保持全绿)

**Interfaces:**
- Produces:

```python
class PolishingEngine:
    async def polish_nodes(
        self,
        nodes: list[DocumentNode],   # 就地修改 node.translated_content/status
        doc: ParsedDocument,         # 供 _build_context 查 chapters/邻段
        analysis: ArticleAnalysis | None,
        on_chunk_done: Callable | None = None,
    ) -> PolishResult
```

`polish_document` 改为:`polish_nodes(doc.top_level_nodes, doc, analysis, on_chunk_done)` 的薄包装(行为不变)。循环体(guard/长度比/heading 校验/on_chunk_done 调用)原样移入 polish_nodes——**不重写逻辑,只挪位置**。

- [ ] **Step 1: 写失败测试**:`test_polish_nodes_targets_subset`——传入 2 个节点的列表,只有它们被润色,provider 调用数 = 2(计数 FakeProvider);`test_polish_document_behavior_unchanged`:现有用例即回归,无需新增。

- [ ] **Step 2: 确认失败**(方法不存在)→ **Step 3: 实现(纯移动)** → **Step 4: 确认新用例 + 现有全绿**

Run: `uv run pytest tests/unit/polishing/ -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit** — `refactor: extract polish_nodes from polish_document for reuse`

---

### Task 8: FulltextPolishingEngine 编排 + 回退

**Files:**
- Create: `src/tech_article_translator/polishing/fulltext_engine.py`
- Test: `tests/unit/polishing/test_fulltext_engine.py`

**Interfaces:**
- Consumes: Task 2/3/4/6 的全部产出、Task 7 的 `polish_nodes`、`PolishingPromptManager.build_fulltext_prompt`、`InlineProtector.restore`、`PolishResult`/`PolishChunkOutcome`(polishing_engine.py)。
- Produces:

```python
class FulltextPolishingEngine:
    def __init__(
        self,
        provider: BaseLLMProvider,
        terminology: TerminologyManager,
        level: str = "deep",
        max_batch_tokens: int = 4000,
        retries: int = 1,
    ) -> None
    async def polish_document(
        self, doc: ParsedDocument, analysis: ArticleAnalysis | None,
        on_chunk_done: Callable | None = None,
    ) -> PolishResult
```

每批流程:`build_batches` → 逐批:跳过判定(批内**全部**活节点 `translated_content is not None` → resume 跳过,不调用 provider——注意用 `is not None` 而非真值,被吸收节点的合法空串不能触发重跑;批内含 `is_manually_edited` 活节点 → 整批跳过:该批活节点 `translation_status=SKIPPED`、不写 translated_content、**不**发 outcome 也不回调 on_chunk_done——manager 的 guard_only 谓词只认 guard:/heading_corrupted/length_ratio issue,发 FAILED outcome 会把任务误标失败,静默跳过则进度 SQL 里 skipped 计数照常前进)→ `build_batch_input` → `build_fulltext_prompt` → `provider.complete(system, user, json_mode=False)` → `restore`(行内占位符失败即视为校验失败)→ `FulltextGuard.validate` → 失败且 retries>0:把 violation 详情拼进 user 消息重试一次 → 仍失败:`PolishingEngine.polish_nodes(batch 活节点)` 回退(其 outcome 并入结果)→ 成功:`graft_batch_output` → 就地写 node(translated_content/status COMPLETED;被吸收节点 content=""、status=COMPLETED;未送模型的活节点 status=SKIPPED)→ 逐活节点(含被吸收者)回调 `on_chunk_done(node, PolishChunkOutcome(node_id, ChunkStatus.COMPLETED))`。

- [ ] **Step 1: 写失败测试**(六个用例,全部用脚本化 FakeProvider——异步 complete 返回预设输出)
  - `test_successful_rewrite_grafts_nodes`:2 段输入,模型返回合并后的 1 段 + 相同标题 → S1 更新、S2 content=""
  - `test_guard_failure_falls_back_to_per_node`:模型首次返回丢占位符的输出,二次仍坏 → 回退路径被调(provider.complete 计数 = 2 + 每节点 1 次)
  - `test_retry_succeeds_after_bad_first_response`:首次坏、重试好 → 不回退,graft 成功
  - `test_manual_edit_batch_skipped`:含 is_manually_edited 节点 → 该批无 provider 调用,原内容不变
  - `test_resume_skips_completed_batches`:活节点已 COMPLETED 的批不产生 provider 调用(Review Focus #3)
  - `test_no_heading_article_single_batch`:纯段落文档跑通(Review Focus #5)

- [ ] **Step 2: 确认失败** → **Step 3: 实现** → **Step 4: 确认通过 + 全模块回归**

Run: `uv run pytest tests/unit/polishing/ -q`

- [ ] **Step 5: Commit** — `feat: fulltext polishing engine with retry and per-node fallback`

---

### Task 9: 任务管理器 / AppService / UI / CLI 接线

**Files:**
- Modify: `src/tech_article_translator/polishing/polishing_task_manager.py`(mode 参数)
- Modify: `src/tech_article_translator/ui/services/app_service.py:410`(mode 参数透传)
- Modify: `src/tech_article_translator/ui/pages/polish_page.py`(模式下拉框)
- Modify: `src/tech_article_translator/main.py`(polish 子命令 `--mode`)
- Test: `tests/unit/ui/test_polish_page.py`(新建)、`tests/unit/polishing/test_polishing_task_manager.py`(扩展或新建)

**Interfaces:**
- Produces: `PolishingTaskManager(..., mode: str = "fulltext")`(`"fulltext" | "segment"`,segment 走现有 PolishingEngine 分支不变);`AppService.start_polishing(..., mode: str = "fulltext")`;polish_page 顶部选项 `润色模式` QComboBox(`全文深度润色`/`逐段润色`,默认全文);CLI `polish --mode {fulltext,segment}` 默认 `fulltext`。

- [ ] **Step 1: 写失败测试**(四个用例)
  - `test_manager_fulltext_mode_uses_fulltext_engine`(FakeProvider + 内存 Database,断言 engine 类被实例化/节点被批处理)
  - `test_manager_segment_mode_unchanged`(现有行为回归:逐段节点全部完成)
  - `test_polish_page_has_mode_combo_default_fulltext`(FakeService + `bridge=None` 同步路径,offscreen)
  - `test_service_passes_mode_to_manager`(Fake manager 记录参数)

- [ ] **Step 2: 确认失败** → **Step 3: 实现**(manager 只改 engine 构造分支;_persist_node/guard_only/进度 SQL 不动)→ **Step 4: 确认通过 + UI 回归**

Run: `uv run pytest tests/unit/ui/ tests/unit/polishing/ -q`

- [ ] **Step 5: Commit** — `feat: wire fulltext polish mode through manager/service/UI/CLI`

---

### Task 10: 端到端验收 + CLAUDE.md 补记

**Files:**
- Create: `tests/acceptance/test_fulltext_polish_e2e.py`
- Modify: `CLAUDE.md`(架构节加一句全文模式说明)

**Interfaces:**
- Consumes: 全部前序产出。

- [ ] **Step 1: 写端到端测试**(内存 DB + 脚本化 FakeProvider)

场景:含 frontmatter/H1/H2/代码块/表格/图片/两段短碎中文段落/数学公式的 markdown → fulltext polish → 断言:(a) 代码块/表格/图片字节不变;(b) 碎段被合并(S2 空);(c) 标题层级不变、文字已换;(d) 数字保持;(e) 导出 markdown 可渲染、无原文泄漏;(f) PolishingTaskManager 持久化后 resume 二次调用零 provider 消耗。

- [ ] **Step 2: 确认失败** → **Step 3: 修到通过**(只许改新模块,不许放松断言)→ **Step 4: 全量回归**

Run: `set -o pipefail && uv run pytest -q | tail -5`
Expected: 全绿

- [ ] **Step 5: CLAUDE.md 架构节追加一行**:全文深度润色模式(批 = H2+token 预算,事后校验,失败回退逐段)。

- [ ] **Step 6: Commit** — `feat: fulltext deep polish end-to-end acceptance`
