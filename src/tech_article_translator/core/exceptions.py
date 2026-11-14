class TranslationAppError(Exception):
    """Base class for all TechArticleTranslator errors."""


class ParseError(TranslationAppError):
    """Raised when source content cannot be parsed reliably."""
