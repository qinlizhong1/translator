"""v005: persist the polishing mode (fulltext/segment).

Without it, resume always falls back to fulltext and silently changes the
behavior of a segment-mode task.
"""

VERSION = 5

MIGRATION_SQL = """
ALTER TABLE translation_tasks ADD COLUMN polishing_mode TEXT;
"""
