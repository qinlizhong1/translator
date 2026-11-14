# 数据库设计

SQLite,路径 `data/database/tat.sqlite3`,迁移用 `PRAGMA user_version`(storage/migrations/vNNN_*.py 顺序执行,当前 v2)。

## 表

- **articles**:id(内容哈希前缀)、title、source_type(markdown/html/url/paste)、source_path/url、original_content、original_content_hash、language、status、时间戳。
- **document_nodes**:主键 (article_id, id) —— node_id(n0001)仅文章内唯一;meta_json 存 rel_lines/grid/level 等;translated_content、translation_status、is_manually_edited。
- **translation_chunks**:主键 (article_id, id);source_text、source_hash(续传跳过判定)、segments/terminology_snapshot/placeholder_map/translated_result 均 JSON;status/retry_count/error_message。
- **terminology**:UNIQUE(source_term, scope, domain);upsert 冲突更新。
- **translation_tasks**:文章级状态机(created→analyzing→ready→translating→checking→completed/failed/cancelled/paused 语义由 cancelled 承载);progress=completed/total。
- **translation_history**:节点级修改历史(old/new/source=engine|manual)。已知限制:无 article 维度(Phase 3 遗留)。
- **app_settings**:key → value_json;白名单拒绝密钥类键;`analysis:{article_id}` 存全文分析,`quality:{article_id}` 存质检结果。

## 关键机制

- 每 chunk 终态立即落盘(先 chunk 行 → 节点批量 → 任务计数,任务计数以 SQL SUM 重算保证跨续传正确)。
- 恢复:孤儿 PROCESSING 重置 PENDING;source_hash 不符的分段强制重跑。
- 连接经 aiosqlite 单连接+锁;**绑定创建它的事件循环**(UI 全部操作走 AsyncBridge 单循环)。
