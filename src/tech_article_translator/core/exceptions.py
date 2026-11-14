class TranslationAppError(Exception):
    """Base class for all TechArticleTranslator errors."""


class ParseError(TranslationAppError):
    """Raised when source content cannot be parsed reliably."""


class TableStructureError(TranslationAppError):
    """Raised when a table's structure cannot be preserved during rebuild."""


class BlockStructureError(TranslationAppError):
    """Raised when a list/quote block's structure cannot be preserved."""
