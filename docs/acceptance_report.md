# TechArticleTranslator 最终验收报告

日期:2026-11-15 · 分支 `phase1-core-engine` · 提交 61+ · 代码/测试约 15.7k 行

## 一、需求 19.7 最终验收清单

| # | 要求 | 证据 |
|---|---|---|
| 1 | 能正常启动 | `test_gui_boots_and_quit`(offscreen 启动退出);用户已实际启动 GUI 验证 |
| 2 | 能导入 Markdown | `test_cli_translate_mock_end_to_end`、拖放/粘贴 UI 测试 |
| 3 | 能处理超长文章 | `test_cli_long_article_30k_words`(30000+ 词,mock 全流程含持久化) |
| 4 | 能调用真实模型 API | DeepSeek 真实翻译验证(2026-11-14,3/3 分段成功);`tests/live/` 3 个 live 测试(默认跳过,配 Key 即跑,不伪造) |
| 5 | 能分段翻译 | Chunker 章节/标题/段落边界全套测试 + 引擎 fixture 验收 |
| 6 | 能保存任务进度 | `test_persisted_translate_*`:逐 chunk 即时落盘,SQLite 任务行 progress=1.0 |
| 7 | 能恢复未完成任务 | `tests/integration/test_resume_e2e.py` 4 场景(30% 中断/断网+429/写库失败/孤儿 PROCESSING);CLI `--resume` 已完成分段不重调(updated_at 不变) |
| 8 | 能完整保留图片 | fixture 验收:数量/顺序/URL 逐项相等;本地复制+重名改存;下载改写含内联图 |
| 9 | 能完整保留代码和公式 | 代码/公式/Mermaid 逐字节比对断言;占位符损坏自动重试 |
| 10 | 能生成中文 Markdown | `data/exports/deepseek-real/article.zh-CN.md`(真实 DeepSeek 译文,integrity ok) |
| 11 | 能导出完整文章资源包 | `export_full` 四件套 + `article.zip`(完整性不过不出包) |
| 12 | 有自动化测试 | **430 通过 / 0 失败**(单元+集成+验收+UI 离屏;live 3 个另计) |
| 13 | 有完整的安装和使用说明 | `docs/installation.md`、`docs/usage.md`、README |

## 二、需求 二十二 交付物对照

1-3 源码/PySide6 桌面应用/SQLite+迁移 ✓ · 4-6 OpenAI/DeepSeek/GLM 集成 ✓(独立 Provider 类 + 工厂)· 7-13 解析保护/分段/术语/断点/图片/质检/双栏编辑 ✓ · 14 Markdown+ZIP 导出 ✓ · 15 自动化测试 ✓ · 16-17 README+八篇文档 ✓

## 三、需求 十八 异常场景(18 项)

| 场景 | 覆盖 |
|---|---|
| 文件不存在 / 无法读取 / 编码错误 | CLI 退出码与提示测试;`UnicodeDecodeError` 拒绝 |
| Markdown 解析失败 | html_to_markdown 空正文 `ParseError` |
| 网页提取失败 | ExtractionError→提示改导入;SSRF/5MB/重定向 5 全套拒绝测试 |
| 图片下载失败 | 保留 URL + failed 记录(respx 404/超限) |
| API Key 错误 | AUTH→整文中止;工厂层友好提示 |
| 网络中断 / 超时 / 限流 / 5xx / 截断 / JSON 坏 / Token 超限 | RetryPolicy 决策表 + respx/MockTransport 映射 + 恢复场景 |
| SQLite 写入失败 | 注入 OperationalError:任务 FAILED、已完成保留 |
| 程序意外退出 | 孤儿 PROCESSING 重置续传 |
| 导出失败 / 磁盘空间不足* | 写盘 OSError 等价模拟:不产半成品、不崩 |

\* 磁盘满无法真实注入,以写盘异常等价覆盖(18 项中唯一模拟项)。

## 四、真实模型验证记录

- **DeepSeek(2026-11-14)**:fixture 文章 3/3 分段一次通过;译文结构保真、术语一致;报告 integrity ok。
- **事件循环缺陷**:真实验证暴露 CLI 双 asyncio.run 崩溃,已修复并加回归(`test_cli_pipeline`)。

## 五、质量体系

- 确定性:QualityChecker(节点对齐/标题/图片/代码/公式/链接/表格/人工豁免)+ 术语一致性;`check` 命令退出码 0/1/2。
- AI 语义:批量结构化建议(六字段),**无写回 API**(反射断言);建议进编辑页提示,DB 逐字节不变有测试。
- 报告:quality_summary good/warn/fail;失败阻断文章文件与 ZIP。

## 六、已知遗留(不影响上述验收)

translation_history 无文章维度;术语一致性无法区分包含式中文变体(文档化);fetch 默认文件名后缀;编辑行长文无高度上限;UI 分段并发固定 1(上下文质量优先)。

## 七、复验命令

```bash
uv run pytest                                   # 430 全绿
TAT_DEEPSEEK_API_KEY=sk-… uv run pytest -m live # 真实 API 冒烟
uv run tech-article-translator gui              # 桌面应用
```
