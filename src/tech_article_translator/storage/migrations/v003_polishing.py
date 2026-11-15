"""v003: polishing mode — add task_type and polishing_level to translation_tasks.

Micro-migration: no new tables. Polishing tasks reuse translation_tasks /
translation_chunks / document_nodes with task_type='polishing'.
"""

VERSION = 3

MIGRATION_SQL = """
ALTER TABLE translation_tasks ADD COLUMN task_type TEXT DEFAULT 'translation';
ALTER TABLE translation_tasks ADD COLUMN polishing_level TEXT;
"""
