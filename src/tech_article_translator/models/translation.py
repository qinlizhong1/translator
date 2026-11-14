from pydantic import BaseModel


class TranslatableSegment(BaseModel):
    segment_id: str
    node_id: str
    text: str
    kind: str = "text"


class SegmentTranslation(BaseModel):
    segment_id: str
    translated_text: str
    issues: list[str] = []


class ChunkTranslationResult(BaseModel):
    chunk_id: str
    translations: list[SegmentTranslation] = []
    issues: list[str] = []


class ChapterAnalysis(BaseModel):
    chapter_id: str
    title: str
    summary: str = ""


class TerminologySuggestion(BaseModel):
    source: str
    target: str
    description: str = ""


class ArticleAnalysis(BaseModel):
    article_title: str
    domain: str = ""
    summary: str = ""
    translation_style: str = "professional"
    chapters: list[ChapterAnalysis] = []
    terminology: list[TerminologySuggestion] = []
    issues: list[str] = []
