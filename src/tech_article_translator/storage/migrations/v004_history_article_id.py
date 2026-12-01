"""v004: scope translation_history to articles.

node ids only unique within an article, so history keyed by node_id alone
mixes rows from different articles. Old rows cannot be attributed reliably
and keep article_id='' (legacy, shown for no article).
"""

VERSION = 4

MIGRATION_SQL = """
ALTER TABLE translation_history ADD COLUMN article_id TEXT NOT NULL DEFAULT '';
CREATE INDEX idx_translation_history_article_node
    ON translation_history(article_id, node_id);
"""
