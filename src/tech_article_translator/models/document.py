from enum import Enum

from pydantic import BaseModel, Field


class NodeType(str, Enum):
    DOCUMENT = "document"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    IMAGE = "image"
    CODE_BLOCK = "code_block"
    INLINE_CODE = "inline_code"
    TABLE = "table"
    BLOCKQUOTE = "blockquote"
    LIST = "list"
    LIST_ITEM = "list_item"
    LINK = "link"
    MATH_BLOCK = "math_block"
    MATH_INLINE = "math_inline"
    HTML_BLOCK = "html_block"
    HTML_INLINE = "html_inline"
    FOOTNOTE_DEF = "footnote_def"
    MERMAID_BLOCK = "mermaid_block"
    YAML_FRONT_MATTER = "yaml_front_matter"


class NodeTranslationStatus(str, Enum):
    PENDING = "pending"
    TRANSLATING = "translating"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class DocumentNode(BaseModel):
    node_id: str = Field(min_length=1)
    node_type: NodeType
    parent_id: str | None = None
    sequence: int
    chapter_id: str
    raw: str
    line_start: int = -1
    line_end: int = -1
    is_translatable: bool = True
    translation_status: NodeTranslationStatus = NodeTranslationStatus.PENDING
    translated_content: str | None = None
    is_manually_edited: bool = False
    meta: dict = {}


class Chapter(BaseModel):
    chapter_id: str
    title: str
    heading_node_id: str | None = None
    summary: str = ""


class ParsedDocument(BaseModel):
    source_text: str
    frontmatter_raw: str | None = None
    nodes: list[DocumentNode] = []
    chapters: list[Chapter] = []

    @property
    def top_level_nodes(self) -> list[DocumentNode]:
        top = [n for n in self.nodes if n.parent_id is None]
        top.sort(key=lambda n: (n.line_start if n.line_start >= 0 else 10**9, n.sequence))
        return top

    def node_by_id(self, node_id: str) -> DocumentNode | None:
        for node in self.nodes:
            if node.node_id == node_id:
                return node
        return None
