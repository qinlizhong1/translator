from enum import Enum

from pydantic import BaseModel

from tech_article_translator.models.terminology import TerminologyEntry
from tech_article_translator.models.translation import (
    ChunkTranslationResult,
    TranslatableSegment,
)


class ChunkStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class ChunkConfig(BaseModel):
    max_input_tokens: int = 60000
    max_output_tokens: int = 8192
    target_tokens_per_chunk: int = 3800
    min_chunk_tokens: int = 200
    context_summary_chars: int = 1200
    max_concurrency: int = 1


class TranslationChunk(BaseModel):
    chunk_id: str
    article_id: str
    chapter_id: str
    sequence: int
    source_node_ids: list[str] = []
    source_text: str
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0
    previous_context: str = ""
    terminology_snapshot: list[TerminologyEntry] = []
    segments: list[TranslatableSegment] = []
    placeholder_map: dict[str, dict[str, str]] = {}
    translation_status: ChunkStatus = ChunkStatus.PENDING
    translated_result: ChunkTranslationResult | None = None
    source_hash: str = ""
    retry_count: int = 0
    error_message: str | None = None
