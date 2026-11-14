"""Markdown -> node tree parser built on markdown-it-py.

Fidelity strategy: every top-level node owns a [line_start, line_end) range
into the source. Protected content is reassembled from the original bytes,
never re-serialized, so code/math/HTML survive translation byte-for-byte.
"""

import re

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin

from tech_article_translator.models import (
    Chapter,
    DocumentNode,
    NodeType,
    NodeTranslationStatus,
    ParsedDocument,
)
from tech_article_translator.parsers.frontmatter import split_frontmatter

_PROTECTED_TYPES = {
    NodeType.CODE_BLOCK,
    NodeType.MATH_BLOCK,
    NodeType.MERMAID_BLOCK,
    NodeType.HTML_BLOCK,
    NodeType.YAML_FRONT_MATTER,
}

_ITEM_MARKER_RE = re.compile(r"^(\s*)(?:([-*+])|(\d+[.)]))\s+")
_QUOTE_PREFIX_RE = re.compile(r"^\s*(>\s?)+")

_LIST_OPEN = ("bullet_list_open", "ordered_list_open")


def _make_markdown_it() -> MarkdownIt:
    return MarkdownIt("gfm-like").use(footnote_plugin).use(dollarmath_plugin)


class MarkdownParser:
    def parse(self, text: str) -> ParsedDocument:
        frontmatter_raw, body = split_frontmatter(text)
        tokens = _make_markdown_it().parse(body)
        state = _ParserState(body, frontmatter_raw, offset=frontmatter_raw.count("\n") if frontmatter_raw else 0)

        if frontmatter_raw is not None:
            state.add_node(
                node_type=NodeType.YAML_FRONT_MATTER,
                raw=frontmatter_raw,
                absolute_lines=(0, frontmatter_raw.count("\n")),
                is_translatable=False,
            )
        state.new_chapter(title="", heading_node_id=None)

        self._process_blocks(
            tokens, 0, len(tokens), level=0, parent_id=None, state=state, container_map=None
        )
        return ParsedDocument(
            source_text=text,
            frontmatter_raw=frontmatter_raw,
            nodes=state.nodes,
            chapters=state.chapters,
        )

    def _process_blocks(
        self,
        tokens: list[Token],
        lo: int,
        hi: int,
        level: int,
        parent_id: str | None,
        state: "_ParserState",
        container_map: list[int] | None = None,
    ) -> None:
        i = lo
        while i < hi:
            token = tokens[i]
            if token.level != level or token.nesting == -1:
                i += 1
                continue

            if token.type == "heading_open":
                text_token = tokens[i + 1]
                chapter = state.new_chapter(title=text_token.content, heading_node_id=None)
                node = state.add_node(
                    node_type=NodeType.HEADING,
                    raw=state.slice(token.map),
                    body_map=token.map,
                    parent_id=parent_id,
                    meta={"level": int(token.tag[1])},
                )
                chapter.heading_node_id = node.node_id
                i += 3
            elif token.type == "paragraph_open":
                self._add_paragraph(tokens, i, parent_id, state, container_map)
                i += 3
            elif token.type == "fence":
                node_type = (
                    NodeType.MERMAID_BLOCK
                    if token.info.strip() == "mermaid"
                    else NodeType.CODE_BLOCK
                )
                state.add_node(
                    node_type=node_type,
                    raw=state.slice(token.map),
                    body_map=token.map,
                    parent_id=parent_id,
                    is_translatable=False,
                    meta={"lang": token.info.strip()},
                )
                i += 1
            elif token.type in ("math_block", "code_block", "hr", "html_block"):
                node_type = {
                    "math_block": NodeType.MATH_BLOCK,
                    "code_block": NodeType.CODE_BLOCK,
                    "hr": NodeType.HTML_BLOCK,
                    "html_block": NodeType.HTML_BLOCK,
                }[token.type]
                state.add_node(
                    node_type=node_type,
                    raw=state.slice(token.map),
                    body_map=token.map,
                    parent_id=parent_id,
                    is_translatable=False,
                )
                i += 1
            elif token.type == "table_open":
                close = self._find_close(tokens, i, "table_close")
                state.add_node(
                    node_type=NodeType.TABLE,
                    raw=state.slice(token.map),
                    body_map=token.map,
                    parent_id=parent_id,
                    meta={"grid": self._extract_grid(tokens, i, close)},
                )
                i = close + 1
            elif token.type == "blockquote_open":
                close = self._find_close(tokens, i, "blockquote_close")
                node = state.add_node(
                    node_type=NodeType.BLOCKQUOTE,
                    raw=self._strip_quote(state.slice(token.map))
                    if container_map is not None
                    else state.slice(token.map),
                    body_map=token.map if container_map is None else None,
                    parent_id=parent_id,
                    meta=self._rel_meta(token.map, container_map),
                )
                if container_map is None:
                    self._process_blocks(
                        tokens, i + 1, close, level + 1, node.node_id, state, container_map=token.map
                    )
                else:
                    self._process_blocks(
                        tokens, i + 1, close, level + 1, node.node_id, state,
                        container_map=token.map,
                    )
                i = close + 1
            elif token.type in _LIST_OPEN:
                close_type = "bullet_list_close" if "bullet" in token.type else "ordered_list_close"
                close = self._find_close(tokens, i, close_type)
                node = state.add_node(
                    node_type=NodeType.LIST,
                    raw=self._strip_quote(state.slice(token.map))
                    if container_map is not None
                    else state.slice(token.map),
                    body_map=token.map if container_map is None else None,
                    parent_id=parent_id,
                    meta={
                        "ordered": token.type.startswith("ordered"),
                        **self._rel_meta(token.map, container_map),
                    },
                )
                self._process_list_items(tokens, i + 1, close, level + 1, node.node_id, state)
                i = close + 1
            elif token.type == "footnote_open":
                inner = self._first_paragraph(tokens, i)
                if inner is not None and tokens[inner].map:
                    state.add_node(
                        node_type=NodeType.FOOTNOTE_DEF,
                        raw=state.slice(tokens[inner].map),
                        body_map=tokens[inner].map,
                        parent_id=None,
                        meta={"label": str(token.meta.get("label", ""))},
                    )
                i += 1
            else:
                i += 1

    def _add_paragraph(
        self,
        tokens: list[Token],
        i: int,
        parent_id: str | None,
        state: "_ParserState",
        container_map: list[int] | None = None,
    ) -> None:
        token = tokens[i]
        image = self._sole_image(tokens[i + 1])
        if image is not None:
            state.add_node(
                node_type=NodeType.IMAGE,
                raw=state.slice(token.map),
                body_map=token.map,
                parent_id=parent_id,
                meta={"url": image.attrs.get("src", ""), "alt": image.content},
            )
        elif container_map is not None:
            state.add_node(
                node_type=NodeType.PARAGRAPH,
                raw=self._strip_quote(state.slice(token.map)),
                parent_id=parent_id,
                meta={
                    "quote_depth": 1,
                    **self._rel_meta(token.map, container_map),
                },
            )
        else:
            state.add_node(
                node_type=NodeType.PARAGRAPH,
                raw=state.slice(token.map),
                body_map=token.map,
                parent_id=parent_id,
            )

    def _sole_image(self, inline: Token) -> Token | None:
        found = None
        for child in inline.children or []:
            if child.type == "image":
                if found is not None:
                    return None
                found = child
            elif child.type != "text" or child.content.strip():
                return None
        return found

    def _process_list_items(
        self,
        tokens: list[Token],
        lo: int,
        hi: int,
        level: int,
        container_id: str,
        state: "_ParserState",
    ) -> None:
        i = lo
        while i < hi:
            token = tokens[i]
            if token.level != level or token.type != "list_item_open":
                i += 1
                continue
            item_close = self._find_close(tokens, i, "list_item_close")
            item_text_created = False
            j = i + 1
            while j < item_close:
                inner = tokens[j]
                if inner.level != level + 1:
                    j += 1
                    continue
                if inner.type == "paragraph_open" and not item_text_created and inner.map:
                    first_line = state.line(inner.map[0]) or ""
                    match = _ITEM_MARKER_RE.match(first_line)
                    marker = (match.group(2) or match.group(3)) if match else ""
                    indent = len(match.group(1)) if match else 0
                    state.add_node(
                        node_type=NodeType.LIST_ITEM,
                        raw=state.slice(inner.map),
                        parent_id=container_id,
                        meta={"marker": marker, "indent": indent},
                    )
                    item_text_created = True
                    j += 3
                elif inner.type in _LIST_OPEN:
                    nested_close_type = (
                        "bullet_list_close" if "bullet" in inner.type else "ordered_list_close"
                    )
                    nested_close = self._find_close(tokens, j, nested_close_type)
                    nested = state.add_node(
                        node_type=NodeType.LIST,
                        raw=state.slice(inner.map) if inner.map else "",
                        parent_id=container_id,
                        meta={"ordered": inner.type.startswith("ordered")},
                    )
                    self._process_list_items(
                        tokens, j + 1, nested_close, level + 2, nested.node_id, state
                    )
                    j = nested_close + 1
                else:
                    j += 1
            i = item_close + 1

    def _find_close(self, tokens: list[Token], open_index: int, close_type: str) -> int:
        open_level = tokens[open_index].level
        for j in range(open_index + 1, len(tokens)):
            if tokens[j].level == open_level and tokens[j].type == close_type:
                return j
        return len(tokens) - 1

    def _first_paragraph(self, tokens: list[Token], open_index: int) -> int | None:
        for j in range(open_index + 1, min(open_index + 6, len(tokens))):
            if tokens[j].type == "paragraph_open":
                return j
            if tokens[j].type == "footnote_close":
                return None
        return None

    def _extract_grid(self, tokens: list[Token], open_index: int, close_index: int) -> list[list[str]]:
        grid: list[list[str]] = []
        row: list[str] | None = None
        for j in range(open_index + 1, close_index):
            token = tokens[j]
            if token.type == "tr_open":
                row = []
            elif token.type in ("th_open", "td_open") and row is not None:
                inline = tokens[j + 1] if j + 1 < len(tokens) else None
                cell = inline.content if inline is not None and inline.type == "inline" else ""
                row.append(cell)
            elif token.type == "tr_close" and row is not None:
                grid.append(row)
                row = None
        return grid

    @staticmethod
    def _rel_meta(body_map: list[int] | None, container_map: list[int] | None) -> dict:
        if body_map is None or container_map is None:
            return {}
        return {
            "rel_lines": (
                body_map[0] - container_map[0],
                body_map[1] - container_map[0],
            )
        }

    def _strip_quote(self, raw: str) -> str:
        lines = raw.splitlines(keepends=True)
        return "".join(
            line[_QUOTE_PREFIX_RE.match(line).end():] if _QUOTE_PREFIX_RE.match(line) else line
            for line in lines
        )


class _ParserState:
    def __init__(self, body: str, frontmatter_raw: str | None, offset: int) -> None:
        self.body_lines = body.splitlines(keepends=True)
        self.offset = offset
        self.nodes: list[DocumentNode] = []
        self.chapters: list[Chapter] = []
        self.sequence = 0
        self.chapter_id = "ch000"

    def slice(self, body_map: list[int]) -> str:
        return "".join(self.body_lines[body_map[0]:body_map[1]])

    def line(self, body_line: int) -> str | None:
        if 0 <= body_line < len(self.body_lines):
            return self.body_lines[body_line]
        return None

    def node_type_of(self, node_id: str) -> NodeType | None:
        for node in self.nodes:
            if node.node_id == node_id:
                return node.node_type
        return None

    def new_chapter(self, title: str, heading_node_id: str | None) -> Chapter:
        index = len(self.chapters)
        self.chapter_id = f"ch{index:03d}"
        chapter = Chapter(
            chapter_id=self.chapter_id, title=title, heading_node_id=heading_node_id
        )
        self.chapters.append(chapter)
        return chapter

    def add_node(
        self,
        node_type: NodeType,
        raw: str,
        body_map: list[int] | None = None,
        absolute_lines: tuple[int, int] | None = None,
        parent_id: str | None = None,
        is_translatable: bool = True,
        meta: dict | None = None,
    ) -> DocumentNode:
        if node_type in _PROTECTED_TYPES:
            is_translatable = False
        self.sequence += 1
        if absolute_lines is not None:
            line_start, line_end = absolute_lines
        elif body_map:
            line_start = body_map[0] + self.offset
            line_end = body_map[1] + self.offset
        else:
            line_start = line_end = -1
        node = DocumentNode(
            node_id=f"n{self.sequence:04d}",
            node_type=node_type,
            parent_id=parent_id,
            sequence=self.sequence,
            chapter_id=self.chapter_id,
            raw=raw,
            line_start=line_start,
            line_end=line_end,
            is_translatable=is_translatable,
            translation_status=(
                NodeTranslationStatus.PENDING if is_translatable else NodeTranslationStatus.SKIPPED
            ),
            meta=meta or {},
        )
        self.nodes.append(node)
        return node
