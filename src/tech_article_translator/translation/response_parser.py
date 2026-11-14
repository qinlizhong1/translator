"""Model response parsing with a bounded repair ladder.

Never fabricates data: missing segments stay missing (recorded as issues),
unknown segments are dropped (recorded), and unfixable JSON raises
INVALID_RESPONSE instead of being saved as a success.
"""

import json
import re

from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.models import (
    ChunkTranslationResult,
    SegmentTranslation,
    TranslationChunk,
)

_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$", re.MULTILINE)
_TRAILING_COMMAS_RE = re.compile(r",(\s*[}\]])")


def parse_json_payload(raw: str) -> dict:
    attempts = [
        raw,
        _FENCE_RE.sub("", raw).strip(),
        _extract_json_object(raw),
    ]
    for candidate in attempts:
        if candidate is None:
            continue
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    last = _TRAILING_COMMAS_RE.sub(r"\1", attempts[2] or raw)
    try:
        payload = json.loads(last)
    except json.JSONDecodeError as error:
        raise ProviderError(
            ProviderErrorKind.INVALID_RESPONSE, f"unfixable JSON: {error}"
        ) from error
    if not isinstance(payload, dict):
        raise ProviderError(ProviderErrorKind.INVALID_RESPONSE, "payload is not an object")
    return payload


def _extract_json_object(raw: str) -> str | None:
    first = raw.find("{")
    last = raw.rfind("}")
    if first == -1 or last <= first:
        return None
    return raw[first : last + 1]


def parse_translation_response(raw: str, chunk: TranslationChunk) -> ChunkTranslationResult:
    payload = parse_json_payload(raw)

    issues: list[str] = []
    model_issues = payload.get("issues")
    if isinstance(model_issues, list):
        issues.extend(str(item) for item in model_issues)

    response_chunk_id = str(payload.get("chunk_id", chunk.chunk_id))
    if response_chunk_id != chunk.chunk_id:
        issues.append(f"chunk_id_mismatch:{response_chunk_id}!={chunk.chunk_id}")

    expected_ids = {segment.segment_id for segment in chunk.segments}
    seen: set[str] = set()
    translations: list[SegmentTranslation] = []

    raw_translations = payload.get("translations")
    if not isinstance(raw_translations, list):
        raise ProviderError(
            ProviderErrorKind.INVALID_RESPONSE, "response has no translations list"
        )

    for item in raw_translations:
        if not isinstance(item, dict):
            issues.append("malformed_translation_entry")
            continue
        segment_id = str(item.get("segment_id", ""))
        translated_text = str(item.get("translated_text", ""))
        if segment_id not in expected_ids:
            issues.append(f"unknown_segment:{segment_id}")
            continue
        if segment_id in seen:
            issues.append(f"duplicate_segment:{segment_id}")
            continue
        seen.add(segment_id)
        if not translated_text.strip():
            issues.append(f"empty_translation:{segment_id}")
        translations.append(
            SegmentTranslation(segment_id=segment_id, translated_text=translated_text)
        )

    for missing in sorted(expected_ids - seen):
        issues.append(f"missing_segment:{missing}")

    return ChunkTranslationResult(
        chunk_id=chunk.chunk_id,
        translations=translations,
        issues=issues,
    )
