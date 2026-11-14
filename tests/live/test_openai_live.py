"""Real-API tests. Skipped by default; run with: uv run pytest -m live

Requires TAT_OPENAI_API_KEY in the environment (optionally TAT_OPENAI_MODEL).
These tests never fake responses — if the API fails, the test fails.
"""

import json
import os

import pytest

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.providers.openai_provider import OpenAIProvider

pytestmark = pytest.mark.live

pytest.importorskip("pytest_asyncio")


@pytest.fixture
def live_provider() -> OpenAIProvider:
    api_key = os.environ.get("TAT_OPENAI_API_KEY")
    if not api_key:
        pytest.skip("TAT_OPENAI_API_KEY not set")
    config = ProviderConfig.from_env("openai")
    config = config.model_copy(update={"api_key": api_key, "timeout": 60.0})
    return OpenAIProvider(config)


async def test_live_translate_returns_valid_json(live_provider):
    system = 'You translate to Chinese. Output only JSON: {"translations":[{"segment_id": "...","translated_text": "..."}],"issues":[]}'
    user = (
        'Translate this segment. 【chunk_id】live-1\n'
        '[{"segment_id": "s1", "text": "The cache line is the unit of transfer."}]'
    )
    raw = await live_provider.translate(system, user)
    data = json.loads(raw)
    assert data["translations"][0]["segment_id"] == "s1"
    assert "缓存" in data["translations"][0]["translated_text"]


async def test_live_analyze_returns_json(live_provider):
    system = "Analyze the article. Output only JSON with keys article_title, domain, summary, translation_style, chapters, terminology."
    user = "Article title: CPU Caches. Body: Cache lines are 64 bytes."
    raw = await live_provider.analyze_article(system, user)
    data = json.loads(raw)
    assert data["article_title"]
