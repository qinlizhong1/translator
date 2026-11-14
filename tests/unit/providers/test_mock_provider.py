import json

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.models import (
    TerminologyEntry,
    TranslationChunk,
    TranslatableSegment,
)
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.prompt_manager import (
    PROMPT_MANAGER,
    TranslationContext,
)


def make_chunk() -> TranslationChunk:
    return TranslationChunk(
        chunk_id="c001",
        article_id="a1",
        chapter_id="ch001",
        sequence=1,
        source_node_ids=["n0002"],
        source_text="The cache line is the unit.",
        segments=[
            TranslatableSegment(segment_id="n0002", node_id="n0002", text="The ⟦P0⟧ is the unit."),
            TranslatableSegment(segment_id="n0003", node_id="n0003", text="Cache hits are fast."),
        ],
        placeholder_map={"n0002": {"⟦P0⟧": "`cache line`"}},
    )


async def test_translate_returns_valid_json_all_segments():
    provider = MockProvider(ProviderConfig(name="mock", model="mock"))
    chunk = make_chunk()
    system, user = PROMPT_MANAGER.build_translation(
        chunk, TranslationContext(terminology=[])
    )
    raw = await provider.translate(system=system, user=user)
    data = json.loads(raw)
    assert data["chunk_id"] == "c001"
    ids = {t["segment_id"] for t in data["translations"]}
    assert ids == {"n0002", "n0003"}


async def test_mock_output_is_clearly_marked_and_keeps_placeholders():
    provider = MockProvider(ProviderConfig(name="mock", model="mock"))
    chunk = make_chunk()
    system, user = PROMPT_MANAGER.build_translation(
        chunk, TranslationContext(terminology=[])
    )
    data = json.loads(await provider.translate(system=system, user=user))
    by_id = {t["segment_id"]: t["translated_text"] for t in data["translations"]}
    assert by_id["n0002"].startswith("【MOCK】")
    assert "⟦P0⟧" in by_id["n0002"]


async def test_mock_analysis_returns_valid_article_analysis_json():
    provider = MockProvider(ProviderConfig(name="mock", model="mock"))
    system, user = PROMPT_MANAGER.build_analysis("Cache", "Cache lines are 64 bytes.")
    data = json.loads(await provider.analyze_article(system=system, user=user))
    assert data["article_title"]
    assert isinstance(data["terminology"], list)
    assert isinstance(data["chapters"], list)


async def test_mock_check_and_summary_return_text():
    provider = MockProvider(ProviderConfig(name="mock", model="mock"))
    system, user = PROMPT_MANAGER.build_context_summary("a", "b", 100)
    assert await provider.summarize_context(system=system, user=user)

    system, user = PROMPT_MANAGER.build_check(
        "Cache", "缓存", [TerminologyEntry(id="t", source_term="Cache", target_term="缓存")]
    )
    data = json.loads(await provider.check_translation(system=system, user=user))
    assert "issues" in data
