# 安装指南

## 环境要求
- macOS(Apple Silicon) / Linux / Windows
- Python 3.12+
- [uv](https://docs.astral.sh/uv/)(推荐)或 pip

## 安装步骤(uv)

```bash
cd TechArticleTranslator
uv sync            # 创建 .venv 并安装全部依赖
uv sync --dev      # 含测试依赖(pytest/pytest-qt/respx)
```

## 安装步骤(pip,备选)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
```

## 验证安装

```bash
uv run pytest                       # 全量测试(默认跳过 live)
uv run python -m tech_article_translator --help
uv run python -m tech_article_translator translate --help
```

## 启动

```bash
uv run tech-article-translator gui                 # 桌面界面
uv run tech-article-translator translate a.md -o out --provider deepseek
```

## 卸载

删除项目目录即可;运行数据都在项目内 `data/`(git 忽略),API Key 在 macOS 钥匙串(服务名 `tech_article_translator`,可用"钥匙串访问"删除)。
