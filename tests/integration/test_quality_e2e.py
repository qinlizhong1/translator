"""Phase 4 end-to-end: quality checks over a real persisted translation."""

import pytest

from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.ui.services import AppService


@pytest.fixture
async def service(tmp_path):
    db = Database(tmp_path / "q-e2e.sqlite3")
    svc = AppService(db)
    await svc.ensure_schema()
    yield svc
    await svc.close()


async def test_clean_translation_passes_all_checks(service, sample_article_text):
    await service.start_translation(
        sample_article_text, "fixture", None,
        provider=MockProvider(), provider_name="mock", model_name="mock",
    )
    article_id = (await service.list_articles())[0].id
    report = await service.run_quality_checks(article_id)
    assert report["passed"] is True
    assert report["quality_summary"] in ("good", "warn")


async def test_damaged_code_surface_in_report_and_editor(service, sample_article_text):
    await service.start_translation(
        sample_article_text, "fixture", None,
        provider=MockProvider(), provider_name="mock", model_name="mock",
    )
    article_id = (await service.list_articles())[0].id
    await service.db.execute(
        "UPDATE document_nodes SET translated_content='```java\\nbroken\\n```\\n' "
        "WHERE article_id=? AND node_type='code_block'",
        (article_id,),
    )

    report = await service.run_quality_checks(article_id)
    assert report["passed"] is False
    assert any(i["code"] == "code_changed" for i in report["structure"])

    rows = await service.load_editor_rows(article_id)
    code_rows = [r for r in rows if r.node_type == "code_block"]
    assert code_rows == []  # code is protected: no editor row; issue in report

    # 损坏的代码块也必须阻断导出
    out_dir = report and (await _export(service, article_id))
    assert out_dir is None


async def _export(service, article_id):
    from pathlib import Path
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        result = await service.export_article(article_id, Path(d))
        return result.md_path


async def test_semantic_suggestions_shown_without_touching_translation(service, tmp_path):
    import json

    from tech_article_translator.core.config import ProviderConfig
    from tech_article_translator.providers.base import BaseLLMProvider

    text = "# T\n\nThe cache line is fast.\n\nThe cache line is safe.\n"
    await service.start_translation(
        text, "t", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    before = await service.db.fetch_all(
        "SELECT id, translated_content FROM document_nodes WHERE article_id=?", (article_id,)
    )

    class SuggestingProvider(MockProvider):
        async def check_translation(self, system, user):
            return json.dumps(
                {
                    "issues": [
                        {
                            "node_id": "n0002",
                            "type": "term_inconsistent",
                            "source": "The cache line is fast.",
                            "current": "当前译文",
                            "suggestion": "建议译文",
                            "severity": "medium",
                        }
                    ]
                },
                ensure_ascii=False,
            )

    report = await service.run_quality_checks(
        article_id, with_semantic=True, provider=SuggestingProvider()
    )
    assert report["semantic"] and report["semantic"][0]["suggestion"] == "建议译文"

    rows = await service.load_editor_rows(article_id)
    hints = [r.issues for r in rows if "建议译文" in r.issues or "semantic" in r.issues]
    assert hints  # 建议进入编辑页提示

    after = await service.db.fetch_all(
        "SELECT id, translated_content FROM document_nodes WHERE article_id=?", (article_id,)
    )
    assert before == after  # 建议绝不改写译文(需求 12.2)
