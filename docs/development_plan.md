# 开发计划与状态

| 阶段 | 内容 | 状态 |
|---|---|---|
| Phase 0 | 架构设计 | 完成 |
| Phase 1 | 核心引擎(解析/保护/分段/分析/术语/引擎/重组/CLI) | 完成 |
| Phase 2 | SQLite+迁移、逐 chunk 落盘、断点续传、RetryPolicy/RateLimiter、钥匙串、本地图片复制 | 完成 |
| Phase 3 | PySide6 桌面 UI(AsyncBridge、全部页面、19.6 验收) | 完成 |
| Phase 4 | 质量控制(结构/图片/术语校验、AI 语义建议、完整导出、check 命令) | 完成 |
| Phase 5 | DeepSeek/GLM Provider、NetGuard+URL 提取、远程图片下载改写、HTML 导入、ZIP | 完成 |
| Phase 6 | 异常补测、live 冒烟、文档、验收报告 | 完成 |

## 已知遗留(不影响交付)
- translation_history 无 article 维度;术语一致性无法区分"包含规定译法"的中文变体;fetch 默认文件名后缀;UI 编辑页高度无上限。
- 计划与裁定记录:docs/superpowers/plans/(各阶段)与 .superpowers/sdd/(git 忽略,含 Ruling 台账)。

## 后续方向
GUI 并发>1 的分段翻译、术语库 UI 文章级作用域、PDF/DOCX 导入、HTML 可见文字翻译配置化。
