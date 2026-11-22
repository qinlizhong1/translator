import asyncio
import json

import pytest

from tech_article_translator.core.config import EngineConfig, ProviderConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import (
    ArticleAnalysis,
    ChunkConfig,
    ChunkStatus,
    NodeTranslationStatus,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.translation_engine import (
    TranslationEngine,
)
from tech_article_translator.translation.terminology_manager import TerminologyManager

DOC_TEXT = (
    "# Engine Test\n\n"
    "First paragraph about caches.\n\n"
    "Second paragraph about threads and `scheduling`.\n\n"
    "## Deeper\n\n"
    "Another paragraph to translate here.\n"
)


def make_analysis() -> ArticleAnalysis:
    return ArticleAnalysis(
        article_title="Engine Test",
        domain="Systems",
        summary="About caches and threads.",
    )


def make_engine(provider) -> TranslationEngine:
    return TranslationEngine(
        provider=provider,
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(
            max_input_tokens=4000, target_tokens_per_chunk=120, min_chunk_tokens=20
        ),
        engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
    )


class FlakyProvider(BaseLLMProvider):
    """Raises RATE_LIMIT once, then delegates to MockProvider."""

    name = "flaky"

    def __init__(self):
        super().__init__(ProviderConfig(name="flaky", model="flaky"))
        self.inner = MockProvider()
        self.translate_calls = 0
        self.rate_limit_once = True

    async def complete(self, system, user, *, json_mode=True):
        return await self.inner.complete(system, user, json_mode=json_mode)

    async def translate(self, system, user):
        self.translate_calls += 1
        if self.rate_limit_once:
            self.rate_limit_once = False
            raise ProviderError(ProviderErrorKind.RATE_LIMIT, "limited", retry_after=9.0)
        return await self.inner.translate(system, user)

    async def analyze_article(self, system, user):
        return await self.inner.analyze_article(system, user)

    async def summarize_context(self, system, user):
        return ""

    async def check_translation(self, system, user):
        return ""


async def test_engine_completes_all_translatable_nodes():
    engine = make_engine(MockProvider())
    doc = MarkdownParser().parse(DOC_TEXT)
    result = await engine.translate_document(doc, make_analysis())
    assert result.aborted_reason is None
    assert result.failed_nodes == 0
    translatable = [n for n in doc.nodes if n.is_translatable]
    assert all(
        n.translation_status == NodeTranslationStatus.COMPLETED for n in translatable
    )
    assert result.completed_nodes == len(translatable)
    assert all(o.status == ChunkStatus.COMPLETED for o in result.outcomes)


async def test_rate_limit_sleeps_with_retry_after(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    provider = FlakyProvider()
    engine = make_engine(provider)
    doc = MarkdownParser().parse(DOC_TEXT)
    result = await engine.translate_document(doc, make_analysis())
    assert sleeps == [9.0]  # one rate-limit hit, honored retry-after
    assert result.failed_nodes == 0
    assert all(o.status == ChunkStatus.COMPLETED for o in result.outcomes)


class GarbageProvider(MockProvider):
    def __init__(self, poison_segment_prefix: str):
        super().__init__()
        self.poison_segment_prefix = poison_segment_prefix

    async def translate(self, system, user):
        if self.poison_segment_prefix in user:
            return "### garbage not json ###"
        return await super().translate(system, user)


async def test_failed_chunk_does_not_block_others():
    doc = MarkdownParser().parse(DOC_TEXT)
    engine = TranslationEngine(
        provider=None,
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(
            max_input_tokens=4000, target_tokens_per_chunk=5, min_chunk_tokens=1
        ),
        engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
    )
    poisoned_paragraph = [n for n in doc.nodes if "First paragraph" in n.raw][0]
    engine.provider = GarbageProvider(poison_segment_prefix=poisoned_paragraph.node_id)
    result = await engine.translate_document(doc, make_analysis())
    failed = [o for o in result.outcomes if o.status == ChunkStatus.FAILED]
    assert failed and failed[0].attempts >= 2
    assert poisoned_paragraph.translation_status == NodeTranslationStatus.FAILED
    # every paragraph in other chunks completed
    others = [
        n
        for n in doc.nodes
        if n.is_translatable and n.node_id != poisoned_paragraph.node_id
    ]
    assert others and all(
        n.translation_status == NodeTranslationStatus.COMPLETED for n in others
    )


class AuthFailProvider(MockProvider):
    def __init__(self, allow_first: int):
        super().__init__()
        self.allow_first = allow_first
        self.calls = 0

    async def translate(self, system, user):
        self.calls += 1
        if self.calls > self.allow_first:
            raise ProviderError(ProviderErrorKind.AUTH, "bad key")
        return await super().translate(system, user)


async def test_auth_error_aborts_and_preserves_completed():
    provider = AuthFailProvider(allow_first=1)
    engine = make_engine(provider)
    doc = MarkdownParser().parse(DOC_TEXT)
    result = await engine.translate_document(doc, make_analysis())
    assert result.aborted_reason == "auth"
    completed_outcomes = [o for o in result.outcomes if o.status == ChunkStatus.COMPLETED]
    assert len(completed_outcomes) == 1
    # not all chunks attempted
    assert provider.calls < len(result.outcomes) + 2


async def test_manually_edited_nodes_not_overwritten():
    engine = make_engine(MockProvider())
    doc = MarkdownParser().parse(DOC_TEXT)
    target = [n for n in doc.nodes if "First paragraph" in n.raw][0]
    target.is_manually_edited = True
    target.translated_content = "人工译文。\n"
    result = await engine.translate_document(doc, make_analysis())
    assert "人工译文。" in target.translated_content
    assert result.failed_nodes == 0


class TestTail:
    def test_tail_starts_at_sentence_boundary(self):
        from tech_article_translator.translation.translation_engine import (
            TranslationEngine,
        )

        text = "前一句完整结束。后半句还在继续没有被截断的问题内容尾巴"
        tail = TranslationEngine._tail(text, 20)
        assert tail.startswith("后半句")  # 不从句中起头

    def test_tail_hard_slice_without_boundary(self):
        from tech_article_translator.translation.translation_engine import (
            TranslationEngine,
        )

        text = "没有任何句读符号的连续文本内容"
        assert TranslationEngine._tail(text, 6) == "连续文本内容"


class TestRetryFeedback:
    async def test_parse_failure_feedback_appended_to_retry_prompt(self):
        import json

        from tech_article_translator.parsers import MarkdownParser
        from tech_article_translator.translation.translation_engine import (
            TranslationEngine,
        )

        users = []
        fail_once = {"done": False}

        class FlakyProvider(MockProvider):
            async def translate(self, system, user):
                users.append(user)
                if not fail_once["done"]:
                    fail_once["done"] = True
                    return "这不是 JSON"
                # 从 prompt 中的 JSON 载荷提取 segment_id(标记定位)
                marker = "【待翻译片段】\n"
                payload_text = user[user.find(marker) + len(marker):]
                payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
                return json.dumps(
                    {
                        "chunk_id": payload[0]["segment_id"].split("#")[0]
                        if "#" in payload[0]["segment_id"]
                        else "c001",
                        "translations": [
                            {"segment_id": item["segment_id"], "translated_text": "译文内容。"}
                            for item in payload
                        ],
                        "issues": [],
                    },
                    ensure_ascii=False,
                )

        engine = TranslationEngine(provider=FlakyProvider(), terminology=TerminologyManager())
        doc = MarkdownParser().parse("# T\n\nHello world again.\n")
        result = await engine.translate_document(doc, None, article_id="a-rf")

        assert result.completed_nodes >= 1
        assert len(users) == 2
        assert "上次输出" in users[1]
        assert "JSON" in users[1] or "json" in users[1]
