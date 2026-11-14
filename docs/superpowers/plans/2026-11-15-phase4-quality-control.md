# TechArticleTranslator Phase 4 实施计划(质量控制)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现需求 十二 的翻译质量检查体系:确定性结构校验器(12.1 全表)、图片完整性、术语一致性、AI 语义检查(仅建议不覆盖,12.2),并产出完整翻译报告与术语表导出(16.2);接入 CLI `check` 命令、任务 CHECKING 状态与编辑页问题提示。

**Architecture:** 新增 `translation/quality_checker.py`(确定性校验,输入原文/译文两个 ParsedDocument + 节点状态)、`translation/semantic_checker.py`(走 provider.check_translation,批量化)、`translation/terminology_checker.py`;扩展 `export/report_generator.py` 与 `MarkdownExporter`(完整目录:article + images/ + translation-glossary.md + translation-report.json)。全部为纯函数/服务,UI 与 CLI 只做接线。

**Tech Stack:** 沿用,无新依赖。

**Spec:** `需求.txt` 十二/16.2/19.5;Phase 1 计划 Review Focus 已钉死部分结构断言,本阶段补全并集中。

**既有接口:** `MarkdownParser`、`ParsedDocument`、`InlineProtector`、`TerminologyManager.select_for_text`、`PROMPT_MANAGER.build_check`、`BaseLLMProvider.check_translation`、`MarkdownExporter`、`ReportGenerator`、`TaskRepository`、`AppService`、`EditorPage.issues_label`。

## Global Constraints

- AI 检查**只能提出建议**,不得未经用户确认覆盖任何译文(需求 12.2 末条)。
- 用户**主动修改**过的受保护内容(is_manually_edited 节点):结构差异降级为 `info` 级"人工修改记录",不判 error(需求 12.1 注)。
- 校验失败不得静默:报告 `integrity=failed` 时禁止产出"看似完整"的文章包(沿用 Phase 1 规则)。
- 语义检查输出必须结构化:`node_id/type/source/current/suggestion/severity(high|medium|low)`(需求 12.2)。
- 报告需含:节点统计、chunk 结果、术语一致性、结构校验、语义检查建议、使用的术语快照(需求 16.2 translation-report.json)。
- 全部 TDD;`set -o pipefail`;AI 检查测试用 FakeProvider,mock 标记不冒充真实。

## Review Focus

1. **校验双解析漂移**:原文/译文各自 parse 后节点对不齐(译文段落合并/拆分)→ 校验按 sequence 对齐并显式报 `node_count_mismatch`,不抛异常(T1)。
2. **人工修改豁免误伤**:人工改了代码/图片(罕见)→ 降级 info 而非 error(T3)。
3. **术语误报**:"Cache"在原文出现 10 次、译文统一"缓存"→ 不报;仅当同一术语存在≥2 种译法才报 inconsistency(T4)。
4. **AI 建议越权**:semantic_checker 无写路径——接口只返回 issues,不返回"新译文"(T5 测试断言无任何 setter 被调)。
5. **报告过度乐观**:有 high 语义问题时报告 `quality.summary` 不得为 "good"(T6)。

---

# 任务分解

### T1: QualityChecker 骨架 + 节点对齐/顺序/标题层级

**Files:** `translation/quality_checker.py`;Test `tests/unit/translation/test_quality_checker.py`
**Interfaces:**
- `@dataclass ValidationIssue: code: str, severity: Literal["error","warning","info"], node_id: str, message: str`
- `@dataclass QualityReport: issues: list[ValidationIssue], passed: bool`(passed = 无 error)
- `class QualityChecker:` `check(original: ParsedDocument, translated: ParsedDocument) -> QualityReport`;内部先 `align_nodes` 按 sequence+node_type 对齐,产出错配列表;校验项:`node_count_mismatch`(error)、`node_order_changed`(error)、`heading_level_changed`(error)。
- [ ] RED:相同文档→passed=True 无 issue;删一段译文→node_count_mismatch;调换两段→node_order_changed;标题 ##→###→heading_level_changed。
- [ ] GREEN → commit `feat: quality checker node alignment and structure`。

### T2: 图片完整性校验

**Interfaces:** `check_images` 加入 QualityChecker:数量/顺序/URL 逐项(`image_count_mismatch`/`image_url_changed`)、文件名与 alt 变化(`image_alt_changed` warning)、本地图片文件缺失(`image_file_missing` warning,基于 source_dir)。
- [ ] RED:URL 改动→error;alt 翻译→不报;alt 被删→warning;本地文件不存在→warning。GREEN → commit `feat: image integrity checks`。

### T3: 代码/公式/链接/表格/Mermaid 校验 + 人工豁免

**Interfaces:** `check_protected`:逐类字节比对原文节点 raw vs 译文节点对应内容(`code_changed`/`math_changed`/`html_changed`/`mermaid_changed` error);链接目标集合有序比对(`link_target_changed` error);表格行列结构(`table_structure_changed` error)。译文侧取节点 final 内容(translated_content or raw)。`manual_edits: set[str]` 参数:命中→severity=info、code=`manual_edit:<类>`。
- [ ] RED:代码被改→error;人工集合含该节点→info;表格列数变→error;链接目标换→error。GREEN → commit `feat: protected structure checks with manual-edit allowance`。

### T4: 术语一致性检查器

**Files:** `translation/terminology_checker.py`
**Interfaces:** `class TerminologyConsistencyChecker:` `check(original_nodes, translated_nodes, terminology: list[TerminologyEntry]) -> list[ValidationIssue]`:对每个在≥2 个节点原文中出现的术语,收集对应译文节点中出现的译法集合;>1 种→`terminology_inconsistent`(warning,列出各译法);术语被译成其他内容但未含规定译法→`terminology_missing`(warning)。中英匹配复用 `TerminologyManager._contains_term` 风格(整词)。
- [ ] RED:两个节点分别"缓存/高速缓存"→inconsistent;统一→无;译文未用规定术语→missing;术语只出现一次→跳过。GREEN → commit `feat: terminology consistency checker`。

### T5: AI 语义检查器(仅建议)

**Files:** `translation/semantic_checker.py`
**Interfaces:**
- `@dataclass SemanticIssue: node_id: str, type: str, source: str, current: str, suggestion: str, severity: str`
- `class SemanticChecker(provider, batch_size=6):` `async check(original: ParsedDocument, translated: ParsedDocument, terminology) -> list[SemanticIssue]`:按章节分组可译节点对(原文/译文),每批一次 `PROMPT_MANAGER.build_check`(串接多段,提示要求逐段输出 issues 数组);响应经 `parse_json_payload`;损坏→`SemanticIssue(type="check_failed", severity="low")` 记录而不中断;**不提供任何写回方法**。
- [ ] RED(FakeProvider 返回固定 issues JSON):正常解析出 SemanticIssue 字段齐全;批>1 时多批调用;坏 JSON→check_failed 记录;类无任何修改译文的方法(反射断言方法名集合)。GREEN → commit `feat: semantic checker suggestions only`。

### T6: 报告生成器扩展 + 术语表 + 完整目录导出

**Files:** Modify `export/report_generator.py`、`export/markdown_exporter.py`
**Interfaces:**
- `ReportGenerator.generate(..., quality: QualityReport|None, semantic: list[SemanticIssue]|None, terminology_issues=None)` → report dict 新增 `structure`/`semantic`/`terminology`/`quality_summary("good"|"warn"|"fail")`。
- `MarkdownExporter.export_full(doc, out_dir, source_dir, quality, semantic, glossary_terms)` → 写 `article.zh-CN.md`、`images/`(ImageManager)、`translation-glossary.md`(表格:英文|中文|说明)、`translation-report.json`;integrity fail 仍阻止文章文件。
- [ ] RED:quality error→summary=fail;high 语义问题→summary≠good;glossary.md 内容含术语行;export_full 四件套齐全。GREEN → commit `feat: full report glossary and directory export`。

### T7: CLI check 命令 + 任务 CHECKING 接线 + AppService

**Files:** Modify `main.py`、`ui/services/app_service.py`、`tasks/task_manager.py`(轻)
**Interfaces:**
- `tat check INPUT [--out REPORT.json] [--semantic --provider X]`:parse+load 若库中有该文(按 hash)→ 用库中译文;否则提示先翻译;确定性校验默认跑,`--semantic` 才调 AI。
- `AppService.run_quality_checks(article_id, with_semantic=False) -> dict`:任务状态置 CHECKING→运行→回写;结果存 `app_settings` 键 `quality:{article_id}`。
- [ ] RED:check 已翻译文章→报告 passed 且退出码 0;未翻译→友好提示退出码 1;--semantic 用 mock。GREEN → commit `feat: check command and quality service`。

### T8: 编辑页问题提示集成 + 端到端验收

**Files:** Modify `ui/pages/editor_page.py`(issues 列展示 quality/semantic)、`ui/services/app_service.py`(load_editor_rows 合并 `quality:{article_id}` 结果);Test `tests/integration/test_quality_e2e.py`
**Interfaces:** EditorRow.issues 增加 quality/semantic 拼接;编辑页增加"质量检查"按钮(bridge 调 run_quality_checks 后重载行)。
- [ ] RED→GREEN 场景:mock 翻译 fixture→run_quality_checks→passed=True 且零 error;人为破坏一节点译文(代码块)→error 出现在报告与 EditorRow.issues;--semantic(mock FakeProvider 注入建议)→建议显示且**译文未被改动**(DB 比对)。
- [ ] `uv run pytest` 全绿;README 增 check 命令;commit `feat: editor quality integration and acceptance`。

## 完成标准
- 12.1 表全部维度有确定性校验与测试;12.2 建议式语义检查可用且无越权写路径;
- `check` 命令 + UI 按钮可用;完整目录导出四件套;全量测试绿。

## Self-Review 记录
- 覆盖:12.1(T1-T3)、12.2(T5/T8)、术语一致性(12.2-4,T4)、16.2 报告与术语表(T6)、CHECKING 状态(T7)、15.5 问题提示(T8)。
- 一致性:ValidationIssue 被 T2/T3/T4/T6/T7 消费;SemanticIssue 被 T6/T7/T8 消费;export_full 签名在 T6 定。
