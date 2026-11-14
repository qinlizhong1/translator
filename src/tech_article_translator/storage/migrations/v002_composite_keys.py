"""v002: composite primary keys for document_nodes and translation_chunks.

Node ids (n0001...) and chunk ids (c001...) are only unique within one
article, so a single-column PK collides across articles. SQLite cannot
ALTER a PK, so both tables are rebuilt (standard 12-step procedure).
"""

VERSION = 2

MIGRATION_SQL = """
CREATE TABLE document_nodes_new (
    id TEXT NOT NULL,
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
    updated_at TEXT NOT NULL,
    PRIMARY KEY (article_id, id)
);

INSERT INTO document_nodes_new SELECT id, article_id, parent_id, node_type,
    sequence, chapter_id, original_content, translated_content, content_hash,
    is_translatable, translation_status, is_manually_edited, meta_json,
    created_at, updated_at FROM document_nodes;

DROP TABLE document_nodes;
ALTER TABLE document_nodes_new RENAME TO document_nodes;
CREATE INDEX idx_document_nodes_article ON document_nodes(article_id);

CREATE TABLE translation_chunks_new (
    id TEXT NOT NULL,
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
    updated_at TEXT NOT NULL,
    PRIMARY KEY (article_id, id)
);

INSERT INTO translation_chunks_new SELECT id, article_id, chapter_id,
    sequence, source_node_ids_json, source_text, source_hash, context_summary,
    terminology_snapshot_json, segments_json, placeholder_map_json,
    estimated_tokens, translated_result_json, status, retry_count,
    error_message, created_at, updated_at FROM translation_chunks;

DROP TABLE translation_chunks;
ALTER TABLE translation_chunks_new RENAME TO translation_chunks;
CREATE INDEX idx_translation_chunks_article ON translation_chunks(article_id, sequence);
"""
