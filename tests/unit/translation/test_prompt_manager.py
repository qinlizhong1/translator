from tech_article_translator.models import (
    TerminologyEntry,
    TranslationChunk,
    TranslatableSegment,
)
from tech_article_translator.translation.prompt_manager import (
    PROMPT_MANAGER,
    STYLE_PRESETS,
    TRANSLATION_RULES,
    TranslationContext,
)


def make_chunk() -> TranslationChunk:
    return TranslationChunk(
        chunk_id="c001",
        article_id="a1",
        chapter_id="ch001",
        sequence=1,
        source_node_ids=["n0002"],
        source_text="The cache line is the unit of transfer.",
        segments=[
            TranslatableSegment(segment_id="n0002", node_id="n0002", text="The ⟦P0⟧ is the unit of transfer.")
        ],
        placeholder_map={"n0002": {"⟦P0⟧": "`cache line`"}},
    )


def make_context(style: str = "professional") -> TranslationContext:
    return TranslationContext(
        article_summary="Article about CPU caches.",
        chapter_title="Cache Lines",
        chapter_summary="Defines cache lines.",
        previous_context="Earlier the article introduced memory hierarchy.",
        terminology=[
            TerminologyEntry(
                id="t1", source_term="Cache Line", target_term="缓存行", priority=5
            )
        ],
        style=style,
    )


class TestRules:
    def test_all_15_rules_verbatim(self):
        assert "1. 忠实原文，不改变原意。" in TRANSLATION_RULES
        assert "7. 专业技术术语严格遵循提供的术语表。" in TRANSLATION_RULES
        assert "15. 不改变原文段落的逻辑顺序。" in TRANSLATION_RULES
        assert TRANSLATION_RULES.count("\n") >= 14

    def test_style_presets_exist(self):
        assert set(STYLE_PRESETS) >= {"professional", "natural", "faithful", "popular"}
        assert all(STYLE_PRESETS.values())


class TestTranslationPrompt:
    def test_system_contains_rules_and_placeholder_warning(self):
        system, _ = PROMPT_MANAGER.build_translation(make_chunk(), make_context())
        assert TRANSLATION_RULES in system
        assert "⟦P" in system
        assert "不得翻译" in system or "必须原样保留" in system

    def test_user_carries_context_terms_and_json_contract(self):
        _, user = PROMPT_MANAGER.build_translation(make_chunk(), make_context())
        assert "CPU caches" in user
        assert "Cache Lines" in user
        assert "缓存行" in user
        assert "n0002" in user
        assert '"segment_id"' in user
        assert "c001" in user

    def test_style_changes_system(self):
        system_a, _ = PROMPT_MANAGER.build_translation(make_chunk(), make_context("professional"))
        system_b, _ = PROMPT_MANAGER.build_translation(make_chunk(), make_context("popular"))
        assert system_a != system_b
        assert "技术科普" in system_b

    def test_custom_style_uses_user_prompt(self):
        context = make_context(style="custom")
        context.custom_prompt = "翻译得幽默一点。"
        system, _ = PROMPT_MANAGER.build_translation(make_chunk(), context)
        assert "翻译得幽默一点。" in system

    def test_segments_serialized_as_json(self):
        _, user = PROMPT_MANAGER.build_translation(make_chunk(), make_context())
        assert '"segment_id": "n0002"' in user or '"segment_id":"n0002"' in user


class TestAnalysisPrompt:
    def test_analysis_contract_fields(self):
        system, user = PROMPT_MANAGER.build_analysis(
            chapter_title="Cache",
            chapter_text="Cache lines are 64 bytes.",
        )
        assert "article_title" in system or "article_title" in user
        assert "terminology" in system or "terminology" in user

    def test_merge_prompt_for_long_articles(self):
        system, user = PROMPT_MANAGER.build_analysis_merge(
            chapter_summaries=[("ch001", "Cache Lines", "About lines.")]
        )
        assert "ch001" in user
        assert "About lines." in user


class TestAuxiliaryPrompts:
    def test_context_summary_prompt(self):
        system, user = PROMPT_MANAGER.build_context_summary(
            prev_text="Cache reduces latency.", prev_translation="缓存降低延迟。", max_chars=200
        )
        assert "Cache reduces latency." in user
        assert "200" in user or "摘要" in system

    def test_check_prompt(self):
        system, user = PROMPT_MANAGER.build_check(
            source="Cache line", translation="缓存行",
            terminology=[TerminologyEntry(id="t", source_term="Cache Line", target_term="缓存行")],
        )
        assert "Cache line" in user
        assert "缓存行" in user
        assert '"severity"' in system or '"severity"' in user


class TestTableHintAndDescriptions:
    def _chunk(self, kinds):
        from tech_article_translator.models import TranslatableSegment, TranslationChunk

        segments = [
            TranslatableSegment(
                segment_id=f"s{i}", node_id="n1", text=f"text {i}", kind=kind
            )
            for i, kind in enumerate(kinds)
        ]
        return TranslationChunk(
            chunk_id="c1", article_id="a", chapter_id="ch000", sequence=1,
            source_node_ids=["n1"], source_text="t",
            segments=segments,
        )

    def test_table_cell_hint_present(self):
        chunk = self._chunk(["text", "table_cell"])
        _, user = PROMPT_MANAGER.build_translation(chunk, TranslationContext())
        assert "表格单元格" in user

    def test_no_table_hint_without_table_segments(self):
        chunk = self._chunk(["text", "heading"])
        _, user = PROMPT_MANAGER.build_translation(chunk, TranslationContext())
        assert "表格单元格" not in user

    def test_terminology_description_rendered(self):
        from tech_article_translator.models import TerminologyEntry

        context = TranslationContext(
            terminology=[
                TerminologyEntry(
                    id="t", source_term="cell", target_term="单元格",
                    description="表格中的基本单位,非生物学细胞",
                )
            ]
        )
        _, user = PROMPT_MANAGER.build_translation(self._chunk(["text"]), context)
        assert "非生物学细胞" in user
