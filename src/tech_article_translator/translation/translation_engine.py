"""Translation engine: orchestrates chunking -> prompt -> provider -> parse
-> placeholder restoration -> codec write-back, with error-driven retries.

Protected structures are reassembled from original bytes by codecs; the
engine never lets model output overwrite code/math/URLs directly.
"""

import asyncio
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.core.exceptions import (
    BlockStructureError,
    ProviderError,
    ProviderErrorKind,
    TableStructureError,
    TranslationAppError,
)
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkConfig,
    ChunkStatus,
    ChunkTranslationResult,
    DocumentNode,
    NodeType,
    NodeTranslationStatus,
    ParsedDocument,
    SegmentTranslation,
    TranslationChunk,
)
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.tasks.retry_manager import RetryPolicy
from tech_article_translator.translation.block_codec import ListCodec, QuoteCodec
from tech_article_translator.translation.chunker import Chunker
from tech_article_translator.translation.inline_protector import InlineProtector
from tech_article_translator.translation.prompt_manager import (
    PROMPT_MANAGER,
    TranslationContext,
)
from tech_article_translator.translation.response_parser import parse_translation_response
from tech_article_translator.translation.table_codec import TableCodec
from tech_article_translator.translation.terminology_manager import TerminologyManager

logger = logging.getLogger("tech_article_translator.translation.engine")

_SENTENCE_SUFFIX_RE = re.compile(r"#s(\d+)$")


def _segment_order_key(segment):
    """Numeric order for #sN sentence parts (string sort puts #s10 before #s2)."""
    match = _SENTENCE_SUFFIX_RE.search(segment.segment_id)
    return (segment.node_id, int(match.group(1)) if match else -1)

ChunkCallback = "Callable[[TranslationChunk, ChunkOutcome], Awaitable[None]]"


@dataclass
class ChunkOutcome:
    chunk_id: str
    status: ChunkStatus
    attempts: int
    issues: list[str] = field(default_factory=list)
    # 容忍类解析诊断(chunk_id 不一致、空源段的空译、被丢弃的未知 segment):
    # 只进报告,不进 error_message —— 成功的 chunk 不携带"错误信息"
    diagnostics: list[str] = field(default_factory=list)


@dataclass
class _SubAttempt:
    """一次子块尝试的结果:restored 成功 / resplit 需缩段 / aborted 中止 / 其余失败。"""

    attempts: int = 0
    issues: list[str] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    restored: dict[str, str] | None = None
    resplit: str | None = None
    aborted: str | None = None


@dataclass
class EngineResult:
    outcomes: list[ChunkOutcome] = field(default_factory=list)
    completed_nodes: int = 0
    failed_nodes: int = 0
    aborted_reason: str | None = None




class TranslationEngine:
    def __init__(
        self,
        provider: BaseLLMProvider,
        terminology: TerminologyManager,
        chunk_config: ChunkConfig | None = None,
        engine_config: EngineConfig | None = None,
        rate_limiter=None,
    ) -> None:
        self.provider = provider
        self.terminology = terminology
        self.chunk_config = chunk_config or ChunkConfig()
        self.engine_config = engine_config or EngineConfig()
        self.rate_limiter = rate_limiter
        self.retry_policy = RetryPolicy(
            max_attempts=self.engine_config.max_attempts,
            backoff_base=self.engine_config.retry_backoff_base,
        )
        self.estimator = TokenEstimator()
        self.protector = InlineProtector()
        self.table_codec = TableCodec()
        self.list_codec = ListCodec()
        self.quote_codec = QuoteCodec()
        self.chunker = Chunker(self.chunk_config, self.estimator, self.protector)

    async def translate_document(
        self,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None,
        article_id: str = "article-001",
        on_chunk_done: "ChunkCallback | None" = None,
        cancel_event: asyncio.Event | None = None,
    ) -> EngineResult:
        if analysis is None:
            analysis = ArticleAnalysis(article_title="", summary="")
        chunks = self.chunker.build_chunks(doc, article_id)
        return await self._run_chunks(
            doc, chunks, analysis, "", on_chunk_done, cancel_event
        )

    async def translate_existing_chunks(
        self,
        doc: ParsedDocument,
        chunks: list[TranslationChunk],
        analysis: ArticleAnalysis | None,
        previous_context_seed: str = "",
        on_chunk_done: "ChunkCallback | None" = None,
        cancel_event: asyncio.Event | None = None,
    ) -> EngineResult:
        """Resume entrypoint: execute stored chunks without re-chunking."""
        if analysis is None:
            analysis = ArticleAnalysis(article_title="", summary="")
        return await self._run_chunks(
            doc, chunks, analysis, previous_context_seed, on_chunk_done, cancel_event
        )

    async def _run_chunks(
        self,
        doc: ParsedDocument,
        chunks: list[TranslationChunk],
        analysis: ArticleAnalysis,
        previous_context: str,
        on_chunk_done: "ChunkCallback | None",
        cancel_event: asyncio.Event | None,
    ) -> EngineResult:
        children_by_parent: dict[str, list[DocumentNode]] = defaultdict(list)
        for node in doc.nodes:
            if node.parent_id:
                children_by_parent[node.parent_id].append(node)

        result = EngineResult()

        def cancel_remaining(from_index: int, reason: str) -> None:
            for remaining in chunks[from_index:]:
                remaining.translation_status = ChunkStatus.CANCELLED
                result.outcomes.append(
                    ChunkOutcome(remaining.chunk_id, ChunkStatus.CANCELLED, 0, [f"skipped:{reason}"])
                )

        for index, chunk in enumerate(chunks):
            if cancel_event is not None and cancel_event.is_set():
                cancel_remaining(index, "cancelled")
                result.aborted_reason = result.aborted_reason or "cancelled"
                logger.info("translation cancelled by request")
                break

            outcome = await self._translate_chunk(
                chunk, doc, analysis, previous_context, children_by_parent
            )
            result.outcomes.append(outcome)
            if outcome.status == ChunkStatus.COMPLETED:
                previous_context = self._tail(
                    "".join(
                        t.translated_text
                        for t in (chunk.translated_result.translations if chunk.translated_result else [])
                    ),
                    self.chunk_config.context_summary_chars,
                )
            elif outcome.status == ChunkStatus.FAILED and outcome.issues and any(
                "abort:" in issue for issue in outcome.issues
            ):
                reason = next(
                    issue.split(":", 1)[1]
                    for issue in outcome.issues
                    if issue.startswith("abort:")
                )
                result.aborted_reason = reason
                logger.error("translation aborted: %s", reason)
                cancel_remaining(index + 1, f"abort:{reason}")
                break

            if on_chunk_done is not None:
                try:
                    await on_chunk_done(chunk, outcome)
                except Exception as error:
                    logger.error("on_chunk_done callback failed: %s", error)
                    result.aborted_reason = "callback_error"
                    cancel_remaining(index + 1, "callback_error")
                    break

        result.completed_nodes = sum(
            1 for n in doc.nodes if n.translation_status == NodeTranslationStatus.COMPLETED
        )
        result.failed_nodes = sum(
            1 for n in doc.nodes if n.translation_status == NodeTranslationStatus.FAILED
        )
        return result

    async def _translate_chunk(
        self,
        chunk: TranslationChunk,
        doc: ParsedDocument,
        analysis: ArticleAnalysis,
        previous_context: str,
        children_by_parent: dict[str, list[DocumentNode]],
    ) -> ChunkOutcome:
        attempts = 0
        issues: list[str] = []
        diagnostics: list[str] = []
        chunk.translation_status = ChunkStatus.PROCESSING
        self._mark_nodes(doc, chunk, NodeTranslationStatus.TRANSLATING)

        # 规格 10.4:截断/上下文超限 → 缩小分段重译。队列按需二分,
        # 各子块的还原结果合并后一次性写回原 chunk(节点只写一次)。
        queue: list[TranslationChunk] = [chunk]
        merged: dict[str, str] = {}
        aborted_reason: str | None = None

        while queue:
            sub = queue.pop(0)
            result = await self._attempt_subchunk(
                sub, doc, analysis, previous_context, children_by_parent
            )
            attempts += result.attempts
            issues.extend(result.issues)
            diagnostics.extend(result.diagnostics)
            if result.resplit is not None:
                halves = self._split_subchunk(sub)
                if halves:
                    logger.info(
                        "chunk %s %s, re-split into %d part(s)",
                        sub.chunk_id, result.resplit, len(halves),
                    )
                    queue.extend(halves)
                    continue
            if result.aborted is not None:
                aborted_reason = result.aborted
                break
            if result.restored is None:
                break
            merged.update(result.restored)

        required = {segment.segment_id for segment in chunk.segments}
        if aborted_reason is not None:
            issues.append(f"abort:{aborted_reason}")
        if aborted_reason is None and set(merged) == required:
            write_issues = self._write_translations(
                doc, chunk, merged, children_by_parent
            )
            if not write_issues:
                parsed = ChunkTranslationResult(
                    chunk_id=chunk.chunk_id,
                    translations=[
                        SegmentTranslation(segment_id=sid, translated_text=text)
                        for sid, text in merged.items()
                    ],
                )
                chunk.translation_status = ChunkStatus.COMPLETED
                chunk.translated_result = parsed
                self._mark_nodes(doc, chunk, NodeTranslationStatus.COMPLETED)
                return ChunkOutcome(
                    chunk.chunk_id, ChunkStatus.COMPLETED, attempts, issues, diagnostics
                )
            issues.extend(f"write:{item}" for item in write_issues)

        chunk.translation_status = ChunkStatus.FAILED
        self._mark_nodes(doc, chunk, NodeTranslationStatus.FAILED)
        return ChunkOutcome(chunk.chunk_id, ChunkStatus.FAILED, attempts, issues, diagnostics)

    async def _attempt_subchunk(
        self,
        chunk: TranslationChunk,
        doc: ParsedDocument,
        analysis: ArticleAnalysis,
        previous_context: str,
        children_by_parent: dict[str, list[DocumentNode]],
    ) -> _SubAttempt:
        """单个(子)块的重试循环:成功返回还原后的译文映射;
        截断/溢出且可再分时返回 resplit;策略中止返回 aborted。"""
        result = _SubAttempt()
        retry_feedback: list[str] = []
        splittable = len(chunk.segments) >= 2

        while True:
            result.attempts += 1
            if self.rate_limiter is not None:
                await self.rate_limiter.acquire()
            context = self._build_context(chunk, doc, analysis, previous_context)
            system, user = PROMPT_MANAGER.build_translation(chunk, context)
            if retry_feedback:
                user = (
                    user
                    + "\n\n【上次输出未通过校验,问题如下,请修正后重新输出】\n- "
                    + "\n- ".join(retry_feedback)
                )
            try:
                raw = await self.provider.translate(system, user)
                parsed = parse_translation_response(raw, chunk)
            except ProviderError as error:
                if (
                    error.kind
                    in (ProviderErrorKind.OUTPUT_TRUNCATED, ProviderErrorKind.CONTEXT_OVERFLOW)
                    and splittable
                ):
                    result.issues.append(
                        f"attempt{result.attempts}:{error.kind.value}:resplit"
                    )
                    result.resplit = error.kind.value
                    return result
                result.issues.append(
                    f"attempt{result.attempts}:{error.kind.value}:{error}"
                )
                if error.kind == ProviderErrorKind.INVALID_RESPONSE:
                    # 输出本身非法(JSON 拆不开)——重试时把错误反馈给模型
                    retry_feedback = [f"上次输出不是合法 JSON:{str(error)[:180]}"]
                decision = self.retry_policy.decide(error, result.attempts)
                if decision.action == "abort":
                    result.issues.append(f"abort:{error.kind.value}")
                    logger.error(
                        "chunk %s aborted after %d attempt(s): %s",
                        chunk.chunk_id, result.attempts, decision.reason,
                    )
                    result.aborted = error.kind.value
                    return result
                if decision.action == "fail":
                    logger.error(
                        "chunk %s failed: %s", chunk.chunk_id, decision.reason
                    )
                    return result
                await self._pause(decision.sleep_seconds)
                continue
            except TranslationAppError as error:
                result.issues.append(f"attempt{result.attempts}:parse:{error}")
                retry_feedback = [f"输出不是合法 JSON({error})"]
                decision = self.retry_policy.decide(
                    None, result.attempts, had_issues=True
                )
                if decision.action == "fail":
                    return result
                await self._pause(decision.sleep_seconds)
                continue

            result.diagnostics.extend(
                f"attempt{result.attempts}:parse:{item}" for item in parsed.issues
            )
            segment_texts = {s.segment_id: s.text for s in chunk.segments}
            empty_issues = [
                f"empty_translation:{translation.segment_id}"
                for translation in parsed.translations
                if not translation.translated_text.strip()
                and segment_texts.get(translation.segment_id, "").strip()
            ]
            if empty_issues:
                # 非空源段被译成空串 = 内容丢失;空源段(如空 image_alt)合法放行
                result.issues.extend(
                    f"attempt{result.attempts}:{item}" for item in empty_issues
                )
                retry_feedback = [
                    f"{item}:非空内容不得译为空字符串" for item in empty_issues
                ]
                decision = self.retry_policy.decide(
                    None, result.attempts, had_issues=True
                )
                if decision.action == "fail":
                    return result
                await self._pause(decision.sleep_seconds)
                continue

            restored, restore_issues = self._restore_translations(chunk, parsed)
            if restore_issues:
                result.issues.extend(
                    f"attempt{result.attempts}:{item}" for item in restore_issues
                )
                retry_feedback = list(restore_issues)
                decision = self.retry_policy.decide(
                    None, result.attempts, had_issues=True
                )
                if decision.action == "fail":
                    return result
                await self._pause(decision.sleep_seconds)
                continue

            result.restored = restored
            return result

    def _split_subchunk(self, chunk: TranslationChunk) -> list[TranslationChunk]:
        segments = chunk.segments
        if len(segments) < 2:
            return []
        middle = len(segments) // 2
        halves = []
        for part in (segments[:middle], segments[middle:]):
            ids = {segment.segment_id for segment in part}
            halves.append(
                chunk.model_copy(
                    update={
                        "segments": list(part),
                        "placeholder_map": {
                            key: value
                            for key, value in chunk.placeholder_map.items()
                            if key in ids
                        },
                        "translated_result": None,
                    }
                )
            )
        return halves

    @staticmethod
    async def _pause(seconds: float) -> None:
        if seconds > 0:
            await asyncio.sleep(seconds)

    def _build_context(
        self,
        chunk: TranslationChunk,
        doc: ParsedDocument,
        analysis: ArticleAnalysis,
        previous_context: str,
    ) -> TranslationContext:
        chunk.previous_context = previous_context
        chapter = next(
            (c for c in doc.chapters if c.chapter_id == chunk.chapter_id), None
        )
        chapter_analysis = next(
            (c for c in analysis.chapters if c.chapter_id == chunk.chapter_id), None
        )
        return TranslationContext(
            article_summary=analysis.summary,
            chapter_title=(chapter.title if chapter else ""),
            chapter_summary=(chapter_analysis.summary if chapter_analysis else ""),
            previous_context=previous_context,
            terminology=self.terminology.snapshot_for_chunk(chunk),
            style=self.engine_config.style,
            custom_prompt=self.engine_config.custom_prompt,
        )

    def _restore_translations(self, chunk: TranslationChunk, parsed) -> tuple[dict[str, str], list[str]]:
        """还原占位符并校验覆盖:失败返回 issues(驱动重试反馈)。"""
        restored: dict[str, str] = {}
        issues: list[str] = []
        for translation in parsed.translations:
            placeholders = chunk.placeholder_map.get(translation.segment_id, {})
            restoration = self.protector.restore(translation.translated_text, placeholders)
            if not restoration.ok:
                issues.append(
                    f"placeholder_damage:{translation.segment_id}"
                    f":missing={restoration.missing}:altered={restoration.altered}"
                )
            restored[translation.segment_id] = restoration.text
        required = {s.segment_id for s in chunk.segments}
        if set(restored) != required:
            issues.append(f"coverage:{len(restored)}/{len(required)}")
        return restored, issues

    def _write_translations(
        self,
        doc: ParsedDocument,
        chunk: TranslationChunk,
        restored: dict[str, str],
        children_by_parent: dict[str, list[DocumentNode]],
    ) -> list[str]:
        written: list[DocumentNode] = []
        issues: list[str] = []

        segments_by_node: dict[str, list] = defaultdict(list)
        for segment in chunk.segments:
            segments_by_node[segment.node_id].append(segment)

        table_cells: dict[str, dict[str, str]] = defaultdict(dict)
        item_texts: dict[str, str] = {}

        for node_id, segments in segments_by_node.items():
            node = doc.node_by_id(node_id)
            if node is None:
                issues.append(f"unknown_node:{node_id}")
                continue
            if node.is_manually_edited:
                continue
            kind = node.node_type
            try:
                if kind == NodeType.HEADING:
                    text = restored[segments[0].segment_id]
                    level = node.meta.get("level", 1)
                    node.translated_content = (
                        f"{'#' * level} {text}{self._ending(node.raw)}"
                    )
                    written.append(node)
                elif kind == NodeType.PARAGRAPH:
                    parts = [
                        restored[s.segment_id]
                        for s in sorted(segments, key=_segment_order_key)
                    ]
                    node.translated_content = "".join(parts) + self._ending(node.raw)
                    written.append(node)
                elif kind == NodeType.IMAGE:
                    alt = restored[segments[0].segment_id]
                    url = node.meta.get("url", "")
                    node.translated_content = f"![{alt}]({url}){self._ending(node.raw)}"
                    written.append(node)
                elif kind == NodeType.FOOTNOTE_DEF:
                    text = restored[segments[0].segment_id]
                    label = node.meta.get("label", "")
                    node.translated_content = f"[^{label}]: {text}{self._ending(node.raw)}"
                    written.append(node)
                elif kind == NodeType.TABLE:
                    for segment in segments:
                        table_cells[node.node_id][segment.segment_id] = restored[
                            segment.segment_id
                        ]
                elif kind == NodeType.LIST_ITEM:
                    item_texts[node.node_id] = restored[segments[0].segment_id]
            except KeyError as error:
                issues.append(f"missing_translation:{error}")

        if issues:
            self._revert(written)
            return issues

        for node_id, cells in table_cells.items():
            node = doc.node_by_id(node_id)
            try:
                node.translated_content = self.table_codec.rebuild(node, cells)
                written.append(node)
            except TableStructureError as error:
                issues.append(f"table_rebuild:{node_id}:{error}")

        def descendants_of(container_id: str, types=None) -> list[DocumentNode]:
            found: list[DocumentNode] = []
            stack = list(children_by_parent.get(container_id, []))
            while stack:
                current = stack.pop(0)
                if types is None or current.node_type in types:
                    found.append(current)
                stack = list(children_by_parent.get(current.node_id, [])) + stack
            found.sort(key=lambda n: n.sequence)
            return found

        def final_of(node: DocumentNode) -> str:
            if node.translated_content is not None:
                return node.translated_content
            return node.raw

        def list_final(container: DocumentNode) -> str:
            items = descendants_of(container.node_id, {NodeType.LIST_ITEM})
            translations = {
                f"{item.node_id}#it": item_texts.get(
                    item.node_id, ListCodec.item_text(item)
                )
                for item in items
            }
            try:
                return self.list_codec.rebuild(container.raw, items, translations)
            except BlockStructureError as error:
                issues.append(f"list_rebuild:{container.node_id}:{error}")
                return container.raw

        quote_containers = [
            n
            for n in doc.nodes
            if n.node_type == NodeType.BLOCKQUOTE and n.parent_id is None
            and any(child.node_id in segments_by_node for child in descendants_of(n.node_id))
        ]

        for container in [
            n for n in doc.nodes
            if n.node_type == NodeType.LIST and n.parent_id is None
            and any(child.node_id in segments_by_node for child in descendants_of(n.node_id))
        ]:
            container.translated_content = list_final(container)
            written.append(container)

        def quote_final(container: DocumentNode) -> str:
            children = sorted(
                children_by_parent.get(container.node_id, []),
                key=lambda n: n.sequence,
            )
            finals = []
            for child in children:
                if child.node_type == NodeType.LIST:
                    finals.append(list_final(child))
                elif child.node_type == NodeType.BLOCKQUOTE:
                    finals.append(quote_final(child))
                else:
                    finals.append(final_of(child))
            try:
                return self.quote_codec.rebuild(container.raw, children, finals)
            except BlockStructureError as error:
                issues.append(f"quote_rebuild:{container.node_id}:{error}")
                return container.raw

        for container in quote_containers:
            container.translated_content = quote_final(container)
            written.append(container)

        if issues:
            self._revert(written)
        return issues

    @staticmethod
    def _revert(written: list[DocumentNode]) -> None:
        for node in written:
            if not node.is_manually_edited:
                node.translated_content = None

    @staticmethod
    def _ending(raw: str) -> str:
        if raw.endswith("\r\n"):
            return "\r\n"
        return "\n" if raw.endswith("\n") else ""

    @staticmethod
    def _mark_nodes(doc: ParsedDocument, chunk: TranslationChunk, status: NodeTranslationStatus) -> None:
        for node_id in chunk.source_node_ids:
            node = doc.node_by_id(node_id)
            if node is not None and node.is_translatable and not node.is_manually_edited:
                node.translation_status = status
                for child in doc.nodes:
                    if child.parent_id and _ancestor_ids(doc, child, node.node_id):
                        if child.is_translatable and not child.is_manually_edited:
                            child.translation_status = status

    @staticmethod
    def _tail(text: str, limit: int) -> str:
        """Tail slice for the next chunk's context, starting at a sentence
        boundary when one is nearby — a mid-sentence head reads like noise."""
        if limit <= 0 or not text:
            return ""
        tail = text[-limit:]
        for index, char in enumerate(tail[:120]):
            if char in "。！？；!?\n":
                return tail[index + 1 :].lstrip()
        return tail


def _ancestor_ids(doc: ParsedDocument, node: DocumentNode, ancestor_id: str) -> bool:
    parent = node.parent_id
    while parent:
        if parent == ancestor_id:
            return True
        parent_node = doc.node_by_id(parent)
        parent = parent_node.parent_id if parent_node else None
    return False
