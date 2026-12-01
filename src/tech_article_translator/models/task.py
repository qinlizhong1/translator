from dataclasses import dataclass, field
from enum import Enum


class TranslationTaskStatus(str, Enum):
    """Article-level task states (spec 10.2)."""

    CREATED = "created"
    ANALYZING = "analyzing"
    READY = "ready"
    TRANSLATING = "translating"
    PAUSED = "paused"
    CHECKING = "checking"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class TranslationTaskRecord:
    id: str
    article_id: str
    provider: str
    model: str
    status: TranslationTaskStatus = TranslationTaskStatus.CREATED
    total_chunks: int = 0
    completed_chunks: int = 0
    failed_chunks: int = 0
    progress: float = 0.0
    started_at: str | None = None
    completed_at: str | None = None
    error_message: str | None = None
    task_type: str = "translation"
    polishing_level: str | None = None
    polishing_mode: str | None = None
    style: str | None = None
    created_at: str = ""
    updated_at: str = ""
