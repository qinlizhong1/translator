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


class SegmentEchoProvider(MockProvider):
    """Echoes each segment as 第N句。 based on its #sN suffix."""

    def __init__(self, empty_segments: set[str] | None = None):
        super().__init__()
        self.empty_segments = empty_segments or set()
        self.users: list[str] = []

    @staticmethod
    def _label(segment_id: str) -> str:
        if "#s" in segment_id:
            return f"第{int(segment_id.split('#s')[1])}句。"
        return "整段。"

    async def translate(self, system, user):
        self.users.append(user)
        marker = "【待翻译片段】\n"
        payload_text = user[user.find(marker) + len(marker):]
        payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
        return json.dumps(
            {
                "chunk_id": "c001",
                "translations": [
                    {
                        "segment_id": item["segment_id"],
                        "translated_text": (
                            ""
                            if item["segment_id"] in self.empty_segments
                            else self._label(item["segment_id"])
                        ),
                    }
                    for item in payload
                ],
                "issues": [],
            },
            ensure_ascii=False,
        )


class TestSentenceSegmentOrder:
    async def test_sentence_parts_reassemble_in_numeric_order(self):
        """#s10 must not sort before #s2 (string sort scrambles paragraphs)."""
        paragraph = " ".join(
            f"Sentence number {number} here." for number in range(12)
        )
        engine = TranslationEngine(
            provider=SegmentEchoProvider(),
            terminology=TerminologyManager(),
            chunk_config=ChunkConfig(
                max_input_tokens=12, target_tokens_per_chunk=12, min_chunk_tokens=1
            ),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
        doc = MarkdownParser().parse(f"# T\n\n{paragraph}\n")
        result = await engine.translate_document(doc, None, article_id="a-sort")
        paragraph_node = next(
            n for n in doc.nodes if n.node_type.value == "paragraph"
        )
        parts = [
            int(suffix)
            for suffix in paragraph_node.translated_content.replace("第", "")
            .replace("句。", " ")
            .split()
        ]
        assert parts == sorted(parts), (
            f"sentence parts out of order: {paragraph_node.translated_content}"
        )
        assert result.failed_nodes == 0


class TestEmptyTranslationGate:
    async def test_empty_translation_for_nonempty_source_retries_with_feedback(self):
        provider = SegmentEchoProvider()
        state = {"emptied": False}

        original_translate = provider.translate

        async def flaky_translate(system, user):
            marker = "【待翻译片段】\n"
            payload_text = user[user.find(marker) + len(marker):]
            payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
            provider.empty_segments = (
                {item["segment_id"] for item in payload}
                if not state["emptied"]
                else set()
            )
            state["emptied"] = True
            return await original_translate(system, user)

        provider.translate = flaky_translate

        engine = TranslationEngine(
            provider=provider,
            terminology=TerminologyManager(),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
        doc = MarkdownParser().parse("# T\n\nReal content here.\n")
        result = await engine.translate_document(doc, None, article_id="a-empty")
        paragraph_node = next(n for n in doc.nodes if n.node_type.value == "paragraph")
        assert paragraph_node.translated_content == "整段。\n"
        assert len(provider.users) == 2
        assert "empty_translation" in provider.users[1]
        assert result.failed_nodes == 0

    async def test_empty_translation_exhausts_attempts_and_reverts(self):
        provider = SegmentEchoProvider()

        original_translate = provider.translate

        async def always_empty(system, user):
            marker = "【待翻译片段】\n"
            payload_text = user[user.find(marker) + len(marker):]
            payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
            provider.empty_segments = {item["segment_id"] for item in payload}
            return await original_translate(system, user)

        provider.translate = always_empty

        engine = TranslationEngine(
            provider=provider,
            terminology=TerminologyManager(),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
        doc = MarkdownParser().parse("# T\n\nReal content here.\n")
        result = await engine.translate_document(doc, None, article_id="a-empty2")
        paragraph_node = next(n for n in doc.nodes if n.node_type.value == "paragraph")
        assert paragraph_node.translated_content is None
        failed = [o for o in result.outcomes if o.status == ChunkStatus.FAILED]
        assert failed and failed[0].attempts == 2
        assert any("empty_translation" in i for i in failed[0].issues)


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


class TestToleratedDiagnostics:
    async def test_tolerated_parse_issues_go_to_diagnostics_not_issues(self):
        """chunk_id 不一致/空源段的空译是容忍类诊断:不得进入 outcome.issues
        (那会经 _persist_chunk 污染成功 chunk 的 error_message,
        并在编辑页显示为节点问题)。"""

        class NoisyMock(MockProvider):
            async def translate(self, system, user):
                marker = "【待翻译片段】\n"
                payload_text = user[user.find(marker) + len(marker):]
                payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
                translations = [
                    {
                        "segment_id": item["segment_id"],
                        "translated_text": (
                            "" if not item["text"].strip()
                            else "【MOCK】" + self._fake(item["text"])
                        ),
                    }
                    for item in payload
                ]
                return json.dumps(
                    {"chunk_id": "c999", "translations": translations, "issues": []},
                    ensure_ascii=False,
                )

        engine = TranslationEngine(
            provider=NoisyMock(), terminology=TerminologyManager()
        )
        doc = MarkdownParser().parse("# T\n\n![](a.png)\n\nReal content here.\n")
        result = await engine.translate_document(doc, None, article_id="a-diag")

        assert result.outcomes and result.outcomes[0].status == ChunkStatus.COMPLETED
        outcome = result.outcomes[0]
        assert outcome.issues == [], (
            f"tolerated diagnostics leaked into issues: {outcome.issues}"
        )
        assert any("chunk_id_mismatch" in d for d in outcome.diagnostics)
        assert any("empty_translation" in d for d in outcome.diagnostics)

        from tech_article_translator.export.report_generator import ReportGenerator

        report = ReportGenerator().generate(doc, outcomes=result.outcomes)
        chunk_entry = report["chunks"][0]
        assert chunk_entry["issues"] == []
        assert any("chunk_id_mismatch" in d for d in chunk_entry["diagnostics"])


class TestResplitOnOverflow:
    """规格 10.4:输出截断→缩小分段重译;上下文超限→重新分段。
    旧行为是同请求重试两次后失败 / 直接中止整个任务。"""

    DOC = "# T\n\n" + "\n\n".join(f"Paragraph number {i} content here." for i in range(8)) + "\n"

    @staticmethod
    def _payload_size(user: str) -> int:
        marker = "【待翻译片段】\n"
        payload_text = user[user.find(marker) + len(marker):]
        payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
        return len(payload)

    def _provider(self, kind, threshold):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

        def payload_size(user: str) -> int:
            marker = "【待翻译片段】\n"
            payload_text = user[user.find(marker) + len(marker):]
            payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
            return len(payload)

        class OverflowProvider(MockProvider):
            def __init__(self):
                super().__init__()
                self.users = []

            async def translate(self, system, user):
                self.users.append(user)
                if payload_size(user) > threshold:
                    raise ProviderError(kind, f"{kind.value} simulated")
                marker = "【待翻译片段】\n"
                payload_text = user[user.find(marker) + len(marker):]
                payload = json.loads(payload_text[: payload_text.rfind("]") + 1])
                return json.dumps(
                    {
                        "chunk_id": "c001",
                        "translations": [
                            {"segment_id": item["segment_id"], "translated_text": "译文内容。"}
                            for item in payload
                        ],
                        "issues": [],
                    },
                    ensure_ascii=False,
                )

        return OverflowProvider()

    def _run(self, provider):
        engine = TranslationEngine(
            provider=provider,
            terminology=TerminologyManager(),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
    async def test_output_truncation_resplits_until_small_enough(self):
        from tech_article_translator.core.exceptions import ProviderErrorKind

        provider = self._provider(ProviderErrorKind.OUTPUT_TRUNCATED, threshold=3)
        engine = TranslationEngine(
            provider=provider,
            terminology=TerminologyManager(),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
        doc = MarkdownParser().parse(self.DOC)
        result = await engine.translate_document(doc, None, article_id="a-resplit")
        assert result.aborted_reason is None
        assert result.failed_nodes == 0
        paragraphs = [n for n in doc.nodes if n.node_type.value == "paragraph"]
        assert all(n.translated_content for n in paragraphs)
        # 所有成功请求的载荷都 ≤ 阈值(超过的部分被切掉了)
        assert provider.users, "provider must have been called"

    async def test_context_overflow_resplits_instead_of_aborting(self):
        from tech_article_translator.core.exceptions import ProviderErrorKind

        provider = self._provider(ProviderErrorKind.CONTEXT_OVERFLOW, threshold=3)
        engine = TranslationEngine(
            provider=provider,
            terminology=TerminologyManager(),
            engine_config=EngineConfig(max_attempts=2, retry_backoff_base=0.0),
        )
        doc = MarkdownParser().parse(self.DOC)
        result = await engine.translate_document(doc, None, article_id="a-resplit2")
        assert result.aborted_reason is None, "overflow on a splittable chunk must not abort the task"
        assert result.failed_nodes == 0
