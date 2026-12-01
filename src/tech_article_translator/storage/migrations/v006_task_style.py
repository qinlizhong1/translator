"""v006: persist the translation task's style.

Resume used to hard-default to professional, silently changing the style of
a natural/faithful/custom task when resumed from the GUI.
"""

VERSION = 6

MIGRATION_SQL = """
ALTER TABLE translation_tasks ADD COLUMN style TEXT;
"""
