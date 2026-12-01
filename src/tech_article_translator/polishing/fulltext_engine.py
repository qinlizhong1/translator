"""FulltextPolishingEngine: chapter-level free rewrite with post-hoc
validation. Each batch (H1/H2 boundary + token budget) goes to the model
in ONE call; the guard validates structure afterwards. Failures retry
once with feedback, then fall back to the per-node engine — never worse
than segment mode. Manually-edited batches are skipped whole."""

import asyncio
import logging

from tech_article_translator.core.exceptions import ProviderError
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkStatus,
    NodeTranslationStatus,
    ParsedDocument,
)
from tech_article_translator.polishing.fulltext_batcher import (
    build_batches,
    build_batch_input,
    graft_batch_output,
)
from tech_article_translator.polishing.fulltext_guard import FulltextGuard
from tech_article_translator.polishing.polishing_engine import (
    PolishingEngine,
    PolishChunkOutcome,
    PolishResult,
)
from tech_article_translator.polishing.polishing_prompt import (
    PolishContext,
    PolishingPromptManager,
)
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.tasks.retry_manager import RetryPolicy
from tech_article_translator.translation.inline_protector import InlineProtector
from tech_article_translator.translation.terminology_manager import TerminologyManager

logger = logging.getLogger("tech_article_translator.polishing.fulltext")


class FulltextPolishingEngine:
    def __init__(
        self,
        provider: BaseLLMProvider,
        terminology: TerminologyManager,
        level: str = "deep",
        max_batch_tokens: int = 4000,
        retries: int = 1,
        max_attempts: int = 3,
        retry_backoff_base: float = 2.0,
    ) -> None:
        self.provider = provider
        self.terminology = terminology
        self.level = level
        self.max_batch_tokens = max_batch_tokens
        self.retries = retries
        self.retry_policy = RetryPolicy(
            max_attempts=max_attempts, backoff_base=retry_backoff_base
        )
        self.estimator = TokenEstimator()
        self.protector = InlineProtector()
        self.prompt_manager = PolishingPromptManager()
        self.guard = FulltextGuard()

    async def polish_document(
        self,
        doc: ParsedDocument,
        analysis: ArticleAnalysis | None,
        on_chunk_done=None,
        cancel_event=None,
    ) -> PolishResult:
        result = PolishResult()
        if analysis is None:
            analysis = ArticleAnalysis(article_title="", summary="")

        batches = build_batches(
            doc.top_level_nodes, self.estimator, self.max_batch_tokens
        )
        prev_polished_tail = ""
        for batch in batches:
            if cancel_event is not None and cancel_event.is_set():
                result.aborted_reason = result.aborted_reason or "cancelled"
                break
            tail = await self._polish_batch(
                doc, batch, analysis, on_chunk_done, result, prev_polished_tail
            )
            if tail:
                prev_polished_tail = tail
        return result

    async def _polish_batch(
        self, doc, batch, analysis, on_chunk_done, result, prev_polished_tail: str = ""
    ) -> str:
        """Returns the batch's polished live-text tail for the next batch's
        context (empty when skipped or on resume)."""
        batch_input = build_batch_input(batch, self.protector)
        for node in batch_input.skipped_nodes:
            node.translation_status = NodeTranslationStatus.SKIPPED
            outcome = PolishChunkOutcome(node.node_id, ChunkStatus.SKIPPED)
            result.outcomes.append(outcome)
            if on_chunk_done:
                awaitable = on_chunk_done(node, outcome)
                if hasattr(awaitable, "__await__"):
                    await awaitable
        live_ids = {n.node_id for n in batch_input.live_nodes}
        skipped_ids = {n.node_id for n in batch_input.skipped_nodes}
        # 列表/表格/引用块:全文重写时按占位符透传,这里经逐段引擎补润色
        structured = [
            n
            for n in batch.nodes
            if n.node_id not in live_ids
            and n.node_id not in skipped_ids
            and n.is_translatable
            and not n.is_manually_edited
        ]

        if not batch_input.live_nodes:
            await self._polish_structured(structured, doc, analysis, on_chunk_done, result)
            return ""

        if all(
            n.translated_content is not None for n in batch_input.live_nodes
        ):
            # resume:活节点已完成,但崩溃前可能没来得及补润色结构化节点
            await self._polish_structured(structured, doc, analysis, on_chunk_done, result)
            return self._live_tail(batch_input.live_nodes)

        if any(n.is_manually_edited for n in batch_input.live_nodes):
            # 人工定稿批整体跳过:不发 outcome(manager guard_only 谓词
            # 不认此 issue),进度靠节点 SKIPPED 状态推进
            for node in batch_input.live_nodes:
                node.translation_status = NodeTranslationStatus.SKIPPED
            logger.info(
                "batch skipped: contains manually edited node %s",
                batch_input.live_nodes[0].node_id,
            )
            return ""

        context = PolishContext(
            article_summary=analysis.summary,
            article_title=analysis.article_title,
            domain=analysis.domain,
            prev_chapter_tail=prev_polished_tail,
            terminology=self.terminology.select_for_text(
                batch_input.text, match_target=True
            ),
        )
        system, user = self.prompt_manager.build_fulltext_prompt(
            batch_input.text, context, self.level
        )

        polished_raw = None
        restored = None
        last_issues: list[str] = []
        for attempt in range(self.retries + 1):
            raw = await self._complete_with_retry(system, user)
            raw = raw.strip()
            restoration = self._restore_with_block_masks(raw, batch_input)
            guard_result = self.guard.validate(batch_input.text, raw)
            if restoration.ok and guard_result.passed:
                polished_raw = raw
                restored = restoration
                break
            last_issues = [f"inline_restore:{','.join(restoration.missing)}"] if not restoration.ok else []
            last_issues += [f"guard:{v.check}:{v.detail}" for v in guard_result.violations]
            logger.info(
                "fulltext batch rejected (attempt %d): %s", attempt + 1, last_issues
            )
            user = (
                user
                + "\n\n【上次输出未通过校验,问题如下】\n- "
                + "\n- ".join(last_issues)
                + "\n请严格按规则重新输出完整章节。"
            )

        if polished_raw is None:
            await self._fallback_per_node(
                doc, batch_input, analysis, on_chunk_done, result, last_issues
            )
            await self._polish_structured(structured, doc, analysis, on_chunk_done, result)
            return self._live_tail(batch_input.live_nodes)

        try:
            updates = graft_batch_output(batch, batch_input, restored.text)
        except ValueError as error:
            logger.warning("graft failed: %s", error)
            await self._fallback_per_node(
                doc, batch_input, analysis, on_chunk_done, result, [str(error)]
            )
            await self._polish_structured(structured, doc, analysis, on_chunk_done, result)
            return self._live_tail(batch_input.live_nodes)

        for update in updates:
            node = doc.node_by_id(update.node_id)
            node.translated_content = update.content
            node.translation_status = NodeTranslationStatus.COMPLETED
        for node in batch_input.live_nodes:
            outcome = PolishChunkOutcome(node.node_id, ChunkStatus.COMPLETED)
            result.outcomes.append(outcome)
            result.polished_nodes += 1
            if on_chunk_done:
                awaitable = on_chunk_done(node, outcome)
                if hasattr(awaitable, "__await__"):
                    await awaitable
        await self._polish_structured(structured, doc, analysis, on_chunk_done, result)
        return self._live_tail(batch_input.live_nodes)

    async def _polish_structured(
        self, nodes, doc, analysis, on_chunk_done, result
    ) -> None:
        """列表/表格/引用块经逐段引擎补润色(含 L1/长度比 guard),
        幂等:已有译文的节点跳过(resume 安全)。"""
        pending = [n for n in nodes if n.translated_content is None]
        if not pending:
            return
        engine = PolishingEngine(
            provider=self.provider, terminology=self.terminology, level=self.level
        )
        structured_result = await engine.polish_nodes(
            pending, doc, analysis, on_chunk_done
        )
        result.outcomes.extend(structured_result.outcomes)
        result.polished_nodes += structured_result.polished_nodes
        result.failed_nodes += structured_result.failed_nodes
        result.guard_rejections += structured_result.guard_rejections

    @staticmethod
    def _live_tail(live_nodes, limit: int = 400) -> str:
        """Polished tail of the batch's live text, feeding the next batch's
        context; empty content (absorbed nodes) contributes nothing."""
        parts = [
            (n.translated_content or "").strip()
            for n in live_nodes
            if n.node_type.value != "heading"
        ]
        text = "".join(parts)
        return text[-limit:] if len(text) > limit else text

    async def _complete(self, system: str, user: str) -> str:
        return await self.provider.complete(system, user, json_mode=False)

    async def _complete_with_retry(self, system: str, user: str) -> str:
        """Provider 层错误按集中式策略重试;AUTH/CONTEXT_OVERFLOW 等中止类
        与重试耗尽一律上抛(任务失败),不静默降级。"""
        attempt = 0
        while True:
            attempt += 1
            try:
                return await self._complete(system, user)
            except ProviderError as error:
                decision = self.retry_policy.decide(error, attempt)
                if decision.action != "retry":
                    raise
                logger.info(
                    "fulltext batch provider error (attempt %d, retry in %.1fs): %s",
                    attempt, decision.sleep_seconds, error,
                )
                if decision.sleep_seconds > 0:
                    await asyncio.sleep(decision.sleep_seconds)

    def _restore_with_block_masks(self, raw: str, batch_input):
        """InlineProtector.restore 会把任何 ⟦..⟧ 视为行内占位符(包括合法的
        ⟦Bn⟧ 块锚点,误报 altered)。先用 ⟪..⟫ 掩码块占位符再还原。"""
        masks: dict[str, str] = {}
        masked = raw
        for index, token in enumerate(batch_input.block_map):
            mask = f"⟪B{index}⟫"
            masks[mask] = token
            masked = masked.replace(token, mask)
        restoration = self.protector.restore(masked, batch_input.inline_placeholders)
        text = restoration.text
        for mask, token in masks.items():
            text = text.replace(mask, token)
        from tech_article_translator.translation.inline_protector import (
            RestorationResult,
        )

        return RestorationResult(
            text=text,
            missing=restoration.missing,
            altered=restoration.altered,
            ok=restoration.ok,
        )

    async def _fallback_per_node(
        self, doc, batch_input, analysis, on_chunk_done, result, issues
    ) -> None:
        logger.info("falling back to per-node polish (%s)", issues)
        fallback = PolishingEngine(
            provider=self.provider, terminology=self.terminology, level=self.level
        )
        fallback_result = await fallback.polish_nodes(
            batch_input.live_nodes, doc, analysis, on_chunk_done
        )
        result.outcomes.extend(fallback_result.outcomes)
        result.polished_nodes += fallback_result.polished_nodes
        result.failed_nodes += fallback_result.failed_nodes
        result.guard_rejections += fallback_result.guard_rejections
