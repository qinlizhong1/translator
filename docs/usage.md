# 使用指南

## 桌面界面(推荐)

```bash
uv run tech-article-translator gui
```

1. **新建翻译**:填 URL(https://…)、选择 .md/.html 文件,或直接粘贴;选风格/模型/远程图片策略 → 开始翻译(自动跳转任务页)。
2. **翻译任务**:进度条与分段明细;暂停(协作取消,成果保留)/恢复(已完成分段不重复调用模型)/取消。
3. **文章编辑**:双栏对照;修改译文后"保存修改"(记入历史,人工段落不会被自动重译覆盖);"重新翻译"单段;"质量检查";"导出"。
4. **术语管理**:增删改、CSV 导入导出、冲突检测。
5. **模型配置**:填 Base URL/模型名,API Key 存钥匙串(不回显);"测试连接";设默认模型。
6. **文章管理**:列表、打开编辑、删除(级联确认)。

## 命令行

```bash
# 翻译(默认持久化,可断点续传)
uv run tech-article-translator translate article.md -o data/exports/a --provider deepseek

# URL 抓取为 Markdown(不翻译)
uv run tech-article-translator fetch https://example.com/post -o data/articles/post.md

# 翻译 URL / HTML / 下载远程图片 / 打包
uv run tech-article-translator translate --url https://example.com/post -o out --provider glm
uv run tech-article-translator translate guide.html -o out --mock
uv run tech-article-translator translate a.md -o out --provider deepseek --images download --zip

# 中断后续传(已完成分段不重复计费)
uv run tech-article-translator translate article.md -o out --provider deepseek --resume

# 质量检查(结构/图片/术语;--semantic 加 AI 建议;退出码 0/1/2)
uv run tech-article-translator check article.md [--semantic --provider deepseek --out report.json]

# 任务与配置
uv run tech-article-translator tasks list
uv run tech-article-translator config set-key deepseek
```

## 导出产物

- 单文件:`article.zh-CN.md` + `translation-report.json`
- `--zip` / 完整导出:加 `images/`、`translation-glossary.md`,打包 `article.zip`(完整性校验不过不出包)

## Mock 模式

`--mock` 使用确定性假翻译(输出带【MOCK】标记),供流程验证,不消耗 API。
