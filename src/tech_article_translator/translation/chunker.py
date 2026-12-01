"""AST-aware chunker: groups whole top-level nodes into token-budgeted chunks.

Priority of boundaries: chapter > heading > paragraph. Protected blocks
(code/math/HTML) travel whole inside a chunk and never contribute segments.
An overlong paragraph is split into sentence-level segments (#s0, #s1, ...)
whose texts concatenate back to the original.
"""

import re
from collections import defaultdict

from tech_article_translator.models import (
    ChunkConfig,
    DocumentNode,
    ParsedDocument,
    TranslationChunk,
    TranslatableSegment,
)
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.inline_protector import InlineProtector
from tech_article_translator.translation.sentence_splitter import SentenceSplitter
from tech_article_translator.translation.table_codec import TableCodec
from tech_article_translator.translation.block_codec import ListCodec

_FOOTNOTE_LABEL = re.compile(r"^\[\^[^\]]+\]:\s*")


class Chunker:
    def __init__(
        self,
        config: ChunkConfig,
        estimator: TokenEstimator | None = None,
        protector: InlineProtector | None = None,
    ) -> None:
        self.config = config
        self.estimator = estimator or TokenEstimator()
        self.protector = protector or InlineProtector()
        self.splitter = SentenceSplitter()
        self.table_codec = TableCodec()
        self.list_codec = ListCodec()

    def build_chunks(self, doc: ParsedDocument, article_id: str) -> list[TranslationChunk]:
        return self.build_chunks_for_nodes(doc, article_id, doc.top_level_nodes)

    def build_chunks_for_nodes(
        self,
        doc: ParsedDocument,
        article_id: str,
        nodes: list[DocumentNode],
    ) -> list[TranslationChunk]:
        """Chunk an explicit subset of top-level nodes (single-node retranslation)."""
        top_nodes = nodes
        children_by_parent: dict[str, list[DocumentNode]] = defaultdict(list)
        for node in doc.nodes:
            if node.parent_id:
                children_by_parent[node.parent_id].append(node)

        owner: dict[str, str] = {}
        subtree: dict[str, list[DocumentNode]] = {}
        for top in top_nodes:
            members: list[DocumentNode] = []
            stack = [top]
            while stack:
                current = stack.pop()
                owner[current.node_id] = top.node_id
                members.append(current)
                stack.extend(children_by_parent.get(current.node_id, []))
            members.sort(key=lambda n: n.sequence)
            subtree[top.node_id] = members

        chunks: list[TranslationChunk] = []
        current_nodes: list[DocumentNode] = []
        current_tokens = 0
        # 中文输出 token 约为英文输入 token 的 2 倍:目标必须同时受
        # 输入上限与输出预算(取半)约束,否则满载 chunk 必然截断
        effective_target = min(
            self.config.target_tokens_per_chunk,
            self.config.max_input_tokens,
            max(1, self.config.max_output_tokens // 2),
        )

        def close_chunk() -> None:
            nonlocal current_nodes, current_tokens
            if not current_nodes:
                return
            sequence = len(chunks) + 1
            source_text = "".join(node.raw for node in current_nodes)
            segments: list[TranslatableSegment] = []
            placeholder_map: dict[str, dict[str, str]] = {}
            for node in current_nodes:
                for segment, placeholders in self._segments_for_subtree(
                    subtree[node.node_id]
                ):
                    segments.append(segment)
                    if placeholders:
                        placeholder_map[segment.segment_id] = placeholders
            chunks.append(
                TranslationChunk(
                    chunk_id=f"c{sequence:03d}",
                    article_id=article_id,
                    chapter_id=current_nodes[0].chapter_id,
                    sequence=sequence,
                    source_node_ids=[node.node_id for node in current_nodes],
                    source_text=source_text,
                    estimated_input_tokens=self.estimator.estimate(source_text),
                    estimated_output_tokens=sum(
                        self.estimator.estimate(s.text) for s in segments
                    ),
                    segments=segments,
                    placeholder_map=placeholder_map,
                )
            )
            current_nodes = []
            current_tokens = 0

        for top in top_nodes:
            node_tokens = self.estimator.estimate(top.raw)
            if current_nodes:
                crosses_chapter = top.chapter_id != current_nodes[0].chapter_id
                chapter_break = (
                    crosses_chapter and current_tokens >= self.config.min_chunk_tokens
                )
                exceeds_target = current_tokens + node_tokens > effective_target
                if chapter_break or exceeds_target:
                    close_chunk()
            current_nodes.append(top)
            current_tokens += node_tokens
        close_chunk()
        return chunks

    def _segments_for_subtree(
        self, members: list[DocumentNode]
    ) -> list[tuple[TranslatableSegment, dict[str, str]]]:
        results: list[tuple[TranslatableSegment, dict[str, str]]] = []
        for node in members:
            if not node.is_translatable:
                continue
            results.extend(self._segments_for_node(node))
        return results

    def _segments_for_node(
        self, node: DocumentNode
    ) -> list[tuple[TranslatableSegment, dict[str, str]]]:
        kind = node.node_type
        if kind.value == "heading":
            return [self._heading_segment(node)]
        if kind.value == "paragraph":
            return self._paragraph_segments(node)
        if kind.value == "image":
            return [self._image_segment(node)]
        if kind.value == "table":
            return self._table_segments(node)
        if kind.value == "list_item":
            return [self._list_item_segment(node)]
        if kind.value == "footnote_def":
            return [self._footnote_segment(node)]
        return []

    def _protect_segment(
        self,
        segment_id: str,
        node_id: str,
        text: str,
        kind: str = "text",
    ) -> tuple[TranslatableSegment, dict[str, str]]:
        protected = self.protector.protect(text)
        segment = TranslatableSegment(
            segment_id=segment_id,
            node_id=node_id,
            text=protected.protected_text,
            kind=kind,
        )
        return segment, protected.placeholders

    def _heading_segment(
        self, node: DocumentNode
    ) -> tuple[TranslatableSegment, dict[str, str]]:
        level = node.meta.get("level", 1)
        text = node.raw
        first_line = text.split("\n", 1)[0]
        stripped = re.sub(rf"^\s*#{{{level}}}\s+", "", first_line)
        return self._protect_segment(node.node_id, node.node_id, stripped, kind="heading")

    def _paragraph_segments(
        self, node: DocumentNode
    ) -> list[tuple[TranslatableSegment, dict[str, str]]]:
        text = node.raw.rstrip("\n")
        if self.estimator.estimate(text) > self.config.max_input_tokens // 2:
            parts = self.splitter.split(
                text, self.config.max_input_tokens // 4, self.estimator
            )
            results = []
            for index, part in enumerate(parts):
                results.append(
                    self._protect_segment(
                        f"{node.node_id}#s{index}", node.node_id, part, kind="sentence"
                    )
                )
            return results
        return [self._protect_segment(node.node_id, node.node_id, text)]

    def _image_segment(
        self, node: DocumentNode
    ) -> tuple[TranslatableSegment, dict[str, str]]:
        alt = node.meta.get("alt", "")
        return self._protect_segment(node.node_id, node.node_id, alt, kind="image_alt")

    def _table_segments(
        self, node: DocumentNode
    ) -> list[tuple[TranslatableSegment, dict[str, str]]]:
        results = []
        for segment in self.table_codec.extract(node):
            results.append(
                self._protect_segment(
                    segment.segment_id, node.node_id, segment.text, kind="table_cell"
                )
            )
        return results

    def _list_item_segment(
        self, node: DocumentNode
    ) -> tuple[TranslatableSegment, dict[str, str]]:
        text = ListCodec.item_text(node)
        return self._protect_segment(
            f"{node.node_id}#it", node.node_id, text, kind="list_item"
        )

    def _footnote_segment(
        self, node: DocumentNode
    ) -> tuple[TranslatableSegment, dict[str, str]]:
        text = _FOOTNOTE_LABEL.sub("", node.raw.rstrip("\n"))
        return self._protect_segment(node.node_id, node.node_id, text, kind="footnote")
