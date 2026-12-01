"""PolishingEngine: per-node Chinese article polishing.

Each translatable top-level node gets its own provider call with heavy
context (chapter + prev polished + next original). This guarantees 1:1
mapping between input and output, preserving structure by construction.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Callable

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.core.exceptions import ProviderError
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkStatus,
    NodeTranslationStatus,
    NodeType,
    ParsedDocument,
)
from tech_article_translator.models import ChunkConfig
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.tasks.retry_manager import RetryPolicy
from tech_article_translator.translation.chunker import Chunker
from tech_article_translator.translation.inline_protector import InlineProtector
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.polishing.polishing_prompt import (
    PolishContext,
    PolishingPromptManager,
)
from tech_article_translator.polishing.semantic_guard import (
    GuardResult,
    SemanticGuardL1,
)

logger = logging.getLogger("tech_article_translator.polishing.engine")


@dataclass
class PolishChunkOutcome:
    node_id: str
    status: ChunkStatus
    guard_result: GuardResult | None = None
    issues: list[str] = field(default_factory=list)


@dataclass
class PolishResult:
    outcomes: list[PolishChunkOutcome] = field(default_factory=list)
    polished_nodes: int = 0
    failed_nodes: int = 0
    guard_rejections: int = 0
    aborted_reason: str | None = None


class PolishingEngine:
    def __init__(
        self,
        provider: BaseLLMProvider,
        terminology: TerminologyManager,
        chunk_config: ChunkConfig | None = None,
        polishing_config: EngineConfig | None = None,
        level: str = "standard",
        context_window: int = 1,
    ) -> None:
        self.provider = provider
        self.context_window = max(1, context_window)
        self.terminology = terminology
        self.chunk_config = chunk_config or ChunkConfig()
        self.polishing_config = polishing_config or EngineConfig()
        self.level = level
        self.retry_policy = RetryPolicy(
            max_attempts=self.polishing_config.max_attempts,
            backoff_base=self.polishing_config.retry_backoff_base,
        )
        self.estimator = TokenEstimator()
        self.protector = InlineProtector()
        self.chunker = Chunker(self.chunk_config, self.estimator, self.protector)
        self.prompt_manager = PolishingPromptManager()
        self.guard_l1 = SemanticGuardL1()

    async def polish_document(
        self,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None,
        on_chunk_done: Callable | None = None,
        cancel_event=None,
    ) -> PolishResult:
        return await self.polish_nodes(
            doc.top_level_nodes, doc, analysis, on_chunk_done, cancel_event
        )

    async def polish_nodes(
        self,
        nodes: list,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None,
        on_chunk_done: Callable | None = None,
        cancel_event=None,
    ) -> PolishResult:
        """Polish the given node objects in place (subset of the doc's
        top-level nodes); reused by the fulltext engine as fallback."""
        if analysis is None:
            analysis = ArticleAnalysis(article_title="", summary="")

        result = PolishResult()
        top_nodes = doc.top_level_nodes
        terminology = self.terminology.list_entries()

        for node in nodes:
            if cancel_event is not None and cancel_event.is_set():
                result.aborted_reason = result.aborted_reason or "cancelled"
                break
            index = next(
                (i for i, n in enumerate(top_nodes) if n.node_id == node.node_id), 0
            )
            if not node.is_translatable or node.is_manually_edited:
                continue

            original_text = node.raw.rstrip("\n")
            if not original_text.strip():
                continue

            import re as _re

            # 跳过纯英文节点(未翻译,非润色目标)
            if not _re.search(r"[一-鿿]", original_text):
                await self._emit_skipped(node, on_chunk_done, result)
                continue

            # 跳过超短非 heading 节点(Medium UI 碎片:"更多的"/"听"/"53"等)
            # 这些不是正文,润色只会导致内容重复和 API 浪费
            stripped_len = len(_re.sub(r"\s|[#*\-|>`]", "", original_text))
            if node.node_type != NodeType.HEADING and stripped_len < 5:
                await self._emit_skipped(node, on_chunk_done, result)
                continue

            context = self._build_context(doc, analysis, node, index, top_nodes)
            system, user = self.prompt_manager.build_polish_prompt(
                original_text, context, self.level
            )

            try:
                polished = await self._complete_with_retry(system, user)
            except Exception as error:
                logger.warning("polish node %s failed: %s", node.node_id, error)
                outcome = PolishChunkOutcome(
                    node.node_id, ChunkStatus.FAILED, issues=[str(error)]
                )
                result.outcomes.append(outcome)
                result.failed_nodes += 1
                if on_chunk_done:
                    _result = on_chunk_done(node, outcome)
                    if hasattr(_result, '__await__'):
                        await _result
                continue

            polished = polished.strip()
            if not polished:
                outcome = PolishChunkOutcome(
                    node.node_id, ChunkStatus.FAILED, issues=["empty_response"]
                )
                result.outcomes.append(outcome)
                result.failed_nodes += 1
                if on_chunk_done:
                    _result = on_chunk_done(node, outcome)
                    if hasattr(_result, '__await__'):
                        await _result
                continue

            # 长度比例校验:润色结果不能是原文的 3 倍以上(防止短碎片被扩展成段落)
            orig_stripped = _re.sub(r"\s|[#*\-|>`]", "", original_text)
            pol_stripped = _re.sub(r"\s|[#*\-|>`]", "", polished)
            ratio_limit = 5 if node.node_type == NodeType.HEADING else 3
            if orig_stripped and len(pol_stripped) > len(orig_stripped) * ratio_limit:
                logger.info(
                    "node %s rejected: polished %d chars vs original %d chars (>3x)",
                    node.node_id, len(pol_stripped), len(orig_stripped),
                )
                result.guard_rejections += 1
                outcome = PolishChunkOutcome(
                    node.node_id, ChunkStatus.FAILED,
                    issues=[f"length_ratio:{len(pol_stripped)}/{len(orig_stripped)}"],
                )
                result.outcomes.append(outcome)
                result.failed_nodes += 1
                if on_chunk_done:
                    _r = on_chunk_done(node, outcome)
                    if hasattr(_r, "__await__"):
                        await _r
                continue

            guard_result = self.guard_l1.check(original_text, polished, terminology)
            if not guard_result.passed:
                logger.info(
                    "node %s rejected by L1: %s",
                    node.node_id,
                    [v.detail for v in guard_result.violations],
                )
                result.guard_rejections += 1
                outcome = PolishChunkOutcome(
                    node.node_id,
                    ChunkStatus.FAILED,
                    guard_result=guard_result,
                    issues=[f"guard:{v.check}:{v.detail}" for v in guard_result.violations],
                )
                result.outcomes.append(outcome)
                result.failed_nodes += 1
                if on_chunk_done:
                    _result = on_chunk_done(node, outcome)
                    if hasattr(_result, '__await__'):
                        await _result
                continue

            if node.node_type == NodeType.HEADING:
                level_num = node.meta.get("level", 1)
                stripped = polished.lstrip("#").strip()
                # heading 润色结果必须是单行、长度接近原文;模型返回
                # 标题+整段正文时拒绝(保留原 heading)
                if "\n" in stripped or len(stripped) > len(original_text) * 3:
                    logger.info(
                        "heading %s polish produced multi-line/oversized output, rejected",
                        node.node_id,
                    )
                    result.guard_rejections += 1
                    outcome = PolishChunkOutcome(
                        node.node_id, ChunkStatus.FAILED,
                        issues=["heading_corrupted:model returned heading+body"],
                    )
                    result.outcomes.append(outcome)
                    result.failed_nodes += 1
                    if on_chunk_done:
                        _r = on_chunk_done(node, outcome)
                        if hasattr(_r, "__await__"):
                            await _r
                    continue
                polished = f"{'#' * level_num} {stripped}"

            node.translated_content = polished + "\n"
            node.translation_status = NodeTranslationStatus.COMPLETED

            outcome = PolishChunkOutcome(node.node_id, ChunkStatus.COMPLETED)
            result.outcomes.append(outcome)
            result.polished_nodes += 1
            if on_chunk_done:
                _r = on_chunk_done(node, outcome)
                if hasattr(_r, "__await__"):
                    await _r

        return result

    async def _emit_skipped(self, node, on_chunk_done, result: PolishResult) -> None:
        """跳过也必须持久化:否则进度永远不满、节点在库里停留在 pending。"""
        node.translation_status = NodeTranslationStatus.SKIPPED
        outcome = PolishChunkOutcome(node.node_id, ChunkStatus.SKIPPED)
        result.outcomes.append(outcome)
        if on_chunk_done:
            awaitable = on_chunk_done(node, outcome)
            if hasattr(awaitable, "__await__"):
                await awaitable

    async def _complete_with_retry(self, system: str, user: str) -> str:
        """Provider 层错误按集中式策略重试;中止类(AUTH/CONTEXT_OVERFLOW)
        上抛终止任务,重试耗尽后由调用处按节点失败处理。"""
        attempt = 0
        while True:
            attempt += 1
            try:
                return await self.provider.complete(system, user, json_mode=False)
            except ProviderError as error:
                decision = self.retry_policy.decide(error, attempt)
                if decision.action != "retry":
                    raise
                logger.info(
                    "polish node provider error (attempt %d, retry in %.1fs): %s",
                    attempt, decision.sleep_seconds, error,
                )
                if decision.sleep_seconds > 0:
                    await asyncio.sleep(decision.sleep_seconds)

    def _build_context(
        self,
        doc: ParsedDocument,
        analysis: ArticleAnalysis,
        current_node,
        index: int,
        all_nodes: list,
    ) -> PolishContext:
        chapter_title = ""
        chapter_summary = ""
        for ch in doc.chapters:
            if ch.chapter_id == current_node.chapter_id:
                chapter_title = ch.title
                break
        for ch in analysis.chapters:
            if ch.chapter_id == current_node.chapter_id:
                chapter_summary = ch.summary
                break

        prev_paragraph_original = ""
        prev_paragraph_polished = ""
        next_paragraph_original = ""

        # 上下文窗口:向前/向后各找 N 个段落
        prev_originals = []
        prev_polisheds = []
        for i in range(index - 1, -1, -1):
            if all_nodes[i].node_type == NodeType.PARAGRAPH:
                prev_originals.insert(0, all_nodes[i].raw.strip()[:200])
                if all_nodes[i].translated_content:
                    prev_polisheds.insert(0, all_nodes[i].translated_content.strip()[-300:])
                if len(prev_originals) >= self.context_window:
                    break

        next_originals = []
        for i in range(index + 1, len(all_nodes)):
            if all_nodes[i].node_type == NodeType.PARAGRAPH:
                next_originals.append(all_nodes[i].raw.strip()[:200])
                if len(next_originals) >= self.context_window:
                    break

        prev_paragraph_original = "\n".join(prev_originals)
        prev_paragraph_polished = "\n".join(prev_polisheds)
        next_paragraph_original = "\n".join(next_originals)

        return PolishContext(
            article_summary=analysis.summary,
            chapter_title=chapter_title,
            chapter_summary=chapter_summary,
            prev_paragraph_original=prev_paragraph_original,
            prev_paragraph_polished=prev_paragraph_polished,
            next_paragraph_original=next_paragraph_original,
            # 润色输入是中文,术语按译名匹配才能带出条目
            terminology=self.terminology.select_for_text(
                current_node.raw, match_target=True
            ),
            style=self.polishing_config.style,
        )
