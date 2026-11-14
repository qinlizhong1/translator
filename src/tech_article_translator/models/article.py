import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel


def compute_content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class Article(BaseModel):
    id: str
    title: str
    source_type: Literal["markdown", "html", "url", "paste"]
    source_path: str | None = None
    source_url: str | None = None
    original_content: str
    original_content_hash: str
    language: str = "en"
    status: str = "created"
    created_at: datetime = datetime.now(UTC)
    updated_at: datetime = datetime.now(UTC)
