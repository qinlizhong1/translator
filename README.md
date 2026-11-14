# TechArticleTranslator

本地运行的 AI 英文技术文章翻译工作台:导入 Markdown/URL/HTML,调用云端大模型分段翻译,完整保留代码、公式、图片与 Markdown 结构,输出中文文章。

## 桌面界面(Phase 3)

```bash
uv run tech-article-translator gui      # 或:uv run python -m tech_article_translator gui
```

界面:首页(最近任务)/ 新建翻译(文件选择-拖放-粘贴)/ 翻译任务(进度-暂停-恢复-取消)/ 文章管理 / 双栏对照编辑(人工修改-单段重译-导出)/ 术语管理(CSV 导入导出-冲突检测)/ 模型配置(钥匙串存 Key-测试连接)/ 系统设置。

- 暂停后恢复:已完成分段不重复调用模型(断点续传)。
- 人工修改过的段落不会被自动重译覆盖。
- API Key 经"模型配置"页存入 macOS 钥匙串,不落库、不回显。

## 质量检查(Phase 4)

```bash
# 确定性校验:结构/图片/术语一致性(退出码 0=通过, 2=发现错误, 1=未翻译)
uv run tech-article-translator check article.md

# 附加 AI 语义检查(仅输出建议,不修改译文)
uv run tech-article-translator check article.md --semantic --provider deepseek
```

桌面端:编辑页"质量检查"按钮;完整导出含 translation-glossary.md 与 translation-report.json(结构/术语/语义三节)。人工修改过的受保护内容降级为"人工修改记录"而非错误。

## 多模型与 Web 输入(Phase 5)

```bash
# URL 抓取(含 SSRF 防护/大小与重定向限制)保存为 Markdown
uv run tech-article-translator fetch https://example.com/post -o data/articles/post.md

# 直接翻译 URL / 本地 HTML;远程图片下载改写;打包 ZIP
uv run tech-article-translator translate --url https://example.com/post --provider glm -o out
uv run tech-article-translator translate guide.html --provider deepseek -o out
uv run tech-article-translator translate a.md -o out --provider deepseek --images download --zip
```

模型:openai / deepseek / glm / mock(`config set-key glm` 后即可用)。桌面端新建页支持 URL 输入、GLM 选择、远程图片"保留 URL/下载本地"。

## 环境变量

通过环境变量(或 `.env` 文件,参考 pydantic-settings)配置模型 API Key:

| 变量 | 说明 |
|---|---|
| `TAT_OPENAI_API_KEY` | OpenAI API Key(必填,使用 openai provider 时) |
| `TAT_OPENAI_BASE_URL` | 可选,自定义 OpenAI 兼容端点 |
| `TAT_OPENAI_MODEL` | 可选,模型名(默认 `gpt-4o-mini`) |

**不要**将 API Key 写入任何源码文件或提交到 Git。

## 开发

```bash
uv sync --dev        # 安装依赖
uv run pytest        # 运行测试(默认跳过 live 测试)
uv run pytest -m live # 真实 API 测试(需配置 Key)
uv run python -m tech_article_translator --help
```

## 使用(Phase 2)

```bash
# 1. 配置 API Key(存入 macOS 钥匙串,输入不回显;也可用环境变量)
tech-article-translator config set-key deepseek
# 或:export TAT_OPENAI_API_KEY=sk-xxx

# 2. 翻译(默认持久化到 data/database/tat.sqlite3,支持断点续传)
tech-article-translator translate article.md -o data/exports/article --provider deepseek

# 3. 中断后恢复(已完成分段不会重复调用模型)
tech-article-translator translate article.md -o data/exports/article --provider deepseek --resume

# 4. 查看任务
tech-article-translator tasks list
tech-article-translator tasks show <task-id>

# 调试解析结果 / 不落库直译
tech-article-translator inspect article.md --tree
tech-article-translator translate article.md -o out --no-db --mock
```

说明:
- 本地图片自动复制到输出目录(保留相对路径,重名改存);远程/Base64 图片引用原样保留。
- 程序中断(Ctrl-C/崩溃)后任务保留在库中,`--resume` 恢复;孤儿 PROCESSING 分段自动重置重跑。
- SQLite 支持版本迁移(`data/database/tat.sqlite3`),API Key 不入库、不入日志。

文档:[安装](docs/installation.md) · [使用](docs/usage.md) · [配置](docs/configuration.md) · [故障排查](docs/troubleshooting.md) · [架构](docs/architecture.md) · [数据库](docs/database.md) · [流水线](docs/translation_pipeline.md) · [测试](docs/testing.md) · [开发计划](docs/development_plan.md) · [验收报告](docs/acceptance_report.md)
