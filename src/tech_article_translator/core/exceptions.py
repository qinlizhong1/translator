from enum import Enum


class TranslationAppError(Exception):
    """Base class for all TechArticleTranslator errors."""


class ParseError(TranslationAppError):
    """Raised when source content cannot be parsed reliably."""


class TableStructureError(TranslationAppError):
    """Raised when a table's structure cannot be preserved during rebuild."""


class BlockStructureError(TranslationAppError):
    """Raised when a list/quote block's structure cannot be preserved."""


class ProviderErrorKind(str, Enum):
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    CONTEXT_OVERFLOW = "context_overflow"
    OUTPUT_TRUNCATED = "output_truncated"
    INVALID_RESPONSE = "invalid_response"
    NETWORK = "network"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class ProviderError(TranslationAppError):
    """Provider failure with a classification that drives retry policy."""

    def __init__(self, kind: ProviderErrorKind, message: str = "", retry_after: float | None = None):
        super().__init__(message or kind.value)
        self.kind = kind
        self.retry_after = retry_after
