"""Initial schema (spec 14.1-14.7)."""

VERSION = 1

MIGRATION_SQL = """
CREATE TABLE articles (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_path TEXT,
    source_url TEXT,
    original_content TEXT NOT NULL,
    original_content_hash TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'created'
);

CREATE TABLE document_nodes (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    parent_id TEXT,
    node_type TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    chapter_id TEXT NOT NULL,
    original_content TEXT NOT NULL,
    translated_content TEXT,
    content_hash TEXT NOT NULL,
    is_translatable INTEGER NOT NULL DEFAULT 1,
    translation_status TEXT NOT NULL DEFAULT 'pending',
    is_manually_edited INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_document_nodes_article ON document_nodes(article_id);

CREATE TABLE translation_chunks (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    source_node_ids_json TEXT NOT NULL DEFAULT '[]',
    source_text TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    context_summary TEXT NOT NULL DEFAULT '',
    terminology_snapshot_json TEXT NOT NULL DEFAULT '[]',
    segments_json TEXT NOT NULL DEFAULT '[]',
    placeholder_map_json TEXT NOT NULL DEFAULT '{}',
    estimated_tokens INTEGER NOT NULL DEFAULT 0,
    translated_result_json TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    retry_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_translation_chunks_article ON translation_chunks(article_id, sequence);

CREATE TABLE terminology (
    id TEXT PRIMARY KEY,
    source_term TEXT NOT NULL,
    target_term TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'global',
    domain TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source_term, scope, domain)
);

CREATE TABLE translation_tasks (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'created',
    total_chunks INTEGER NOT NULL DEFAULT 0,
    completed_chunks INTEGER NOT NULL DEFAULT 0,
    failed_chunks INTEGER NOT NULL DEFAULT 0,
    progress REAL NOT NULL DEFAULT 0.0,
    started_at TEXT,
    completed_at TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_translation_tasks_article ON translation_tasks(article_id);

CREATE TABLE translation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id TEXT NOT NULL,
    old_translation TEXT,
    new_translation TEXT,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""
