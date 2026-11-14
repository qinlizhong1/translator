# TechArticleTranslator 架构设计

> 依据 `需求.txt` 与 `docs/superpowers/plans/2026-11-14-phase1-core-engine.md`(Phase 0 交付物)。

## 模块依赖关系(自底向上)

```
core(config/exceptions/logger/events)
  ↑
models(article/document/chunk/translation/terminology —— Pydantic 领域模型)
  ↑
parsers(frontmatter → markdown_parser)            ── 产出 ParsedDocument(节点树+行号区间)
  ↑
translation(inline_protector → block_codec, table_codec → reassembler,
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
- **D2 翻译单元 = segment**:节点 1..n 个 segment。段落/标题/列表项 = 1 个(经占位符保护);表格 = 每个非空单元格一个(`{node_id}#r{r}c{c}`);超长段落按句子切分(`{node_id}#s{i}`)。AI 只见 segment 列表,JSON 返回 `segment_id → translated_text`,映射回节点由程序完成。
- **D3 占位符**:行内代码/行内公式/链接与图片的 URL/脚注引用/autolink/HTML 标签 → `⟦P{n}⟧`。`<kbd>/<code>/<samp>/<var>` 整体保护(含内部文字),其余 HTML 标签只保护标签本身。还原后校验 missing/altered。
- **D4 容器节点**:blockquote 解析出子节点(记录前缀 `>`);list 的每个叶子 item 为子节点。子节点译文经 codec 重组回父节点 raw,重组器只认顶层节点区间。
- **D5 Token 估算**:保守启发式 `tokens ≈ ascii_chars/4 + non_ascii_chars`,Provider 可覆写 `estimate_tokens`。分段预算留 25% 余量;上下文超限错误由 Provider 错误分类捕获。
- **D6 Provider 抽象**:translate/analyze_article/summarize_context/check_translation + complete;统一 `ProviderError(kind)`:AUTH/RATE_LIMIT(retry_after)/CONTEXT_OVERFLOW/OUTPUT_TRUNCATED/INVALID_RESPONSE/NETWORK/TIMEOUT/UNKNOWN。
- **D7 上下文衔接**:每 chunk 携带全文摘要 + 章节标题/摘要 + 前一 chunk 尾部 + 术语快照。默认顺序执行保证上文可得;并发>1 时上文退化为前 chunk 原文尾部。
- **D8 状态**:Phase 1 领域对象内 `translation_status`;SQLite 持久化与断点续传在 Phase 2 落地。

## 技术风险与对策

| 风险 | 对策 |
|---|---|
| 模型输出破坏占位符/结构 | 还原校验 + 整 chunk 重试,失败标记人工处理 |
| JSON 输出不可靠 | json_object 模式 + 修复阶梯 + 有限重试 |
| 表格/列表重建漂移 | Codec 维度/标记计数校验,不符即失败 |
| Token 估算偏差导致超限 | 保守系数 + CONTEXT_OVERFLOW 错误显式上报 |
| 30000 词文章成本 | 默认并发 1、目标 2800 token/chunk、章节分批分析 |

## 阶段路线图

- **Phase 1**:核心引擎 + CLI,mock 与 live 双模式测试。
- **Phase 2**:SQLite + 迁移、任务调度(限速/退避/429)、断点续传、keyring、日志完善。
- **Phase 3**:PySide6 桌面 UI。
- **Phase 4**:质量检查(结构校验、图片完整性、术语一致性、AI 语义检查、报告)。
- **Phase 5**:DeepSeek/GLM Provider、URL 提取、图片下载、HTML 导入、ZIP 导出。
- **Phase 6**:全套验收测试 + README 与文档交付。
