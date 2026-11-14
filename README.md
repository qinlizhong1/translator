# TechArticleTranslator

本地运行的 AI 英文技术文章翻译工作台:导入 Markdown/URL/HTML,调用云端大模型分段翻译,完整保留代码、公式、图片与 Markdown 结构,输出中文文章。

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

详细文档见 `docs/`。
