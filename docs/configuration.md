# 配置说明

## API Key(优先级:环境变量 → 钥匙串)

| Provider | 环境变量 | 默认 Base URL | 默认模型 |
|---|---|---|---|
| OpenAI | `TAT_OPENAI_API_KEY` | 官方 | gpt-4o-mini |
| DeepSeek | `TAT_DEEPSEEK_API_KEY` | https://api.deepseek.com | deepseek-chat |
| 智谱 GLM | `TAT_GLM_API_KEY` | https://open.bigmodel.cn/api/paas/v4 | glm-4-flash |

- 每项均可覆盖 `TAT_<NAME>_BASE_URL` / `TAT_<NAME>_MODEL`。
- 推荐:`config set-key <provider>`(存 macOS 钥匙串,服务名 `tech_article_translator`)。
- `.env` 文件(KEY=VALUE)会被 CLI 自动加载,已有环境变量优先;`.env` 已被 git 忽略。
- Key 不入库、不入日志、不写入任何设置文件。

## 翻译参数(CLI)

| 参数 | 默认 | 说明 |
|---|---|---|
| `--style` | professional | professional/natural/faithful/popular |
| `--target-tokens` | 2800 | 每分段目标 token(估算) |
| `--max-input-tokens` | 60000 | 单请求上限(保守估算) |
| `--images` | keep | keep=保留远程 URL;download=下载改写本地引用 |

## 持久化设置(app_settings 表)

`style` / `target_tokens` / `export_dir` / `default_provider` / `image_mode` / `providers`(模型列表,不含 Key)。写入白名单拦截含 key/secret/token 的键。

## 数据位置

- 数据库:`data/database/tat.sqlite3`(PRAGMA user_version 迁移,当前 v2)
- 日志:`data/logs/tat.log`(轮转 5MB×3)
- 导出:`data/exports/…`
