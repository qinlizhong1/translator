import json

import pytest

from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import TranslationChunk, TranslatableSegment
from tech_article_translator.translation.response_parser import (
    parse_json_payload,
    parse_translation_response,
)


def make_chunk() -> TranslationChunk:
    return TranslationChunk(
        chunk_id="c001",
        article_id="a1",
        chapter_id="ch001",
        sequence=1,
        source_node_ids=["n0002"],
        source_text="text",
        segments=[
            TranslatableSegment(segment_id="n0002", node_id="n0002", text="A"),
            TranslatableSegment(segment_id="n0003", node_id="n0003", text="B"),
        ],
    )


GOOD = json.dumps(
    {
        "chunk_id": "c001",
        "translations": [
            {"segment_id": "n0002", "translated_text": "甲"},
            {"segment_id": "n0003", "translated_text": "乙"},
        ],
        "issues": [],
    },
    ensure_ascii=False,
)


class TestParseJsonPayload:
    def test_plain_json(self):
        assert parse_json_payload('{"a": 1}') == {"a": 1}

    def test_fenced_json_repaired(self):
        raw = "```json\n{\"a\": 1}\n```"
        assert parse_json_payload(raw) == {"a": 1}

    def test_prose_wrapped_json_repaired(self):
        raw = 'Here is the result: {"a": 1} hope it helps'
        assert parse_json_payload(raw) == {"a": 1}

    def test_trailing_comma_repaired(self):
        assert parse_json_payload('{"a": [1, 2,],}') == {"a": [1, 2]}

    def test_unfixable_json_raises_invalid_response(self):
        with pytest.raises(ProviderError) as exc_info:
            parse_json_payload('{"a": [1,, 2} and {"b": broken')
        assert exc_info.value.kind == ProviderErrorKind.INVALID_RESPONSE

    def test_non_object_payload_raises(self):
        with pytest.raises(ProviderError):
            parse_json_payload("[1, 2, 3]")


class TestParseTranslationResponse:
    def test_valid_response(self):
        result = parse_translation_response(GOOD, make_chunk())
        assert result.chunk_id == "c001"
        assert [t.segment_id for t in result.translations] == ["n0002", "n0003"]
        assert result.issues == []

    def test_missing_segment_recorded_not_fabricated(self):
        raw = json.dumps(
            {
                "chunk_id": "c001",
                "translations": [{"segment_id": "n0002", "translated_text": "甲"}],
                "issues": [],
            }
        )
        result = parse_translation_response(raw, make_chunk())
        assert result.issues == ["missing_segment:n0003"]
        assert len(result.translations) == 1

    def test_unknown_segment_ignored_with_issue(self):
        raw = json.dumps(
            {
                "chunk_id": "c001",
                "translations": [
                    {"segment_id": "n0002", "translated_text": "甲"},
                    {"segment_id": "n0003", "translated_text": "乙"},
                    {"segment_id": "zzz", "translated_text": "?"},
                ],
                "issues": [],
            }
        )
        result = parse_translation_response(raw, make_chunk())
        assert "unknown_segment:zzz" in result.issues
        assert len(result.translations) == 2

    def test_chunk_id_mismatch_is_issue_not_error(self):
        raw = json.dumps(
            {
                "chunk_id": "c999",
                "translations": [
                    {"segment_id": "n0002", "translated_text": "甲"},
                    {"segment_id": "n0003", "translated_text": "乙"},
                ],
                "issues": [],
            }
        )
        result = parse_translation_response(raw, make_chunk())
        assert any("chunk_id" in issue for issue in result.issues)
        assert len(result.translations) == 2

    def test_empty_translated_text_flagged(self):
        raw = json.dumps(
            {
                "chunk_id": "c001",
                "translations": [
                    {"segment_id": "n0002", "translated_text": ""},
                    {"segment_id": "n0003", "translated_text": "乙"},
                ],
                "issues": [],
            }
        )
        result = parse_translation_response(raw, make_chunk())
        assert any("empty" in issue for issue in result.issues)

    def test_model_issues_passthrough(self):
        raw = json.dumps(
            {
                "chunk_id": "c001",
                "translations": [
                    {"segment_id": "n0002", "translated_text": "甲"},
                    {"segment_id": "n0003", "translated_text": "乙"},
                ],
                "issues": ["source ambiguity in segment 1"],
            }
        )
        result = parse_translation_response(raw, make_chunk())
        assert "source ambiguity in segment 1" in result.issues
