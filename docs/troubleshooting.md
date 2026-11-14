# 故障排查

| 症状 | 原因与处理 |
|---|---|
| 未配置 API Key | `config set-key deepseek`(或对应 provider);或设 `TAT_…_API_KEY` 环境变量/`.env` |
| 401/认证失败 | Key 无效;任务会**立即中止**(不重试),换 Key 后 `--resume` 续传 |
| 429 限流 | 自动按 Retry-After 等待重试;持续限流请降低并发/稍后再试 |
| 输出被截断 | 首次自动重试;再次截断该分段标记失败,可减小 `--target-tokens` 后重译 |
| 上下文超限 | 自动中止;调小 `--target-tokens` |
| JSON 解析失败 | 自动修复(剥围栏/截取/去尾逗号)有限次;仍失败标记分段,单独重译即可 |
| 翻译到一半退出/断网 | 直接 `--resume` 续传,已完成分段不重复调用模型 |
| URL 抓取被拒绝 | SSRF 守卫:仅公网 http/https、≤5MB、重定向≤5;内网地址一律拒绝。请改存网页为 .html 后导入 |
| 远程图片下载失败 | 引用保留原 URL 并在输出提示;可用 `--images download` 重试或手动保存 |
| 图片不显示 | 本地图片已自动复制到输出目录(相对路径不变);若源文件本就缺失会提示 missing |
| 导出没有文章文件 | 完整性校验未过(报告 `integrity: failed` 有明细):常见为受保护内容被改坏;修复后重新导出 |
| 数据库锁定/损坏 | 单进程使用;损坏可删 `data/database/tat.sqlite3`(会丢任务历史,译文文件不受影响) |
| 界面按钮无响应 | 看 `data/logs/tat.log` 后台错误;重启 gui 会从数据库恢复状态 |
| 查看详细日志 | `data/logs/tat.log`(含 task/chunk/模型/重试/耗时;不含 Key) |

## 测试连接

模型配置页"测试连接",或命令行快速验证 Key:

```bash
uv run python -c "
import asyncio
from tech_article_translator.providers.factory import build_provider
p = build_provider('deepseek')
print(asyncio.run(p.complete('Reply with: pong', 'ping', json_mode=False)))"
```
