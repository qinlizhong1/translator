import pytest

from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.ui.services import AppService

TEXT = "# Title\n\nFirst paragraph body.\n\n```python\nx = 1\n```\n"


@pytest.fixture
async def service(tmp_path):
    db = Database(tmp_path / "q.sqlite3")
    svc = AppService(db)
    await svc.ensure_schema()
    await svc.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    yield svc
    await svc.close()


async def test_run_quality_checks_clean(service):
    article_id = (await service.list_articles())[0].id
    report = await service.run_quality_checks(article_id)
    assert report["quality_summary"] in ("good", "warn")
    assert report["passed"] is True
    stored = await service.get_setting(f"quality:{article_id}")
    assert stored["quality_summary"] == report["quality_summary"]


async def test_run_quality_checks_detects_damage(service, tmp_path):
    article_id = (await service.list_articles())[0].id
    # 直接破坏库中的代码节点译文
    await service.db.execute(
        "UPDATE document_nodes SET translated_content='```python\\nx = 2\\n```\\n' "
        "WHERE article_id=? AND node_type='code_block'",
        (article_id,),
    )
    report = await service.run_quality_checks(article_id, source_dir=tmp_path)
    assert report["passed"] is False
    codes = [i["code"] for i in report["structure"]]
    assert "code_changed" in codes


async def test_run_quality_checks_with_semantic_mock(service):
    article_id = (await service.list_articles())[0].id
    report = await service.run_quality_checks(
        article_id, with_semantic=True, provider=MockProvider()
    )
    assert "semantic" in report
    assert isinstance(report["semantic"], list)


async def test_checking_status_transitions(service):
    article_id = (await service.list_articles())[0].id
    seen = []
    original_update = service.tasks.update

    async def spy(task):
        seen.append(task.status.value)
        await original_update(task)

    service.tasks.update = spy
    await service.run_quality_checks(article_id)
    assert "checking" in seen
