import pytest

from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.storage.database import Database
from tech_article_translator.ui.services import AppService

TEXT = "# Title\n\nFirst paragraph body.\n\nSecond paragraph body.\n"


@pytest.fixture
async def service(tmp_path):
    db = Database(tmp_path / "svc.sqlite3")
    svc = AppService(db)
    await svc.ensure_schema()
    yield svc
    await svc.close()


async def test_start_translation_reports_progress_and_persists(service):
    events = []

    def on_progress(chunk, outcome):
        events.append((chunk.chunk_id, outcome.status.value))

    result = await service.start_translation(
        TEXT, "My Title", None,
        provider=MockProvider(), provider_name="mock", model_name="mock",
        progress_callback=on_progress,
    )
    assert result.aborted_reason is None
    assert result.failed_nodes == 0
    assert events and all(status == "completed" for _, status in events)

    tasks = await service.list_tasks()
    assert len(tasks) == 1
    assert tasks[0].status.value == "completed"
    articles = await service.list_articles()
    assert articles[0].title == "My Title"


async def test_editor_rows_reflect_state(service):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    rows = await service.load_editor_rows(article_id)
    assert rows
    assert all(row.translated for row in rows if row.node_type == "paragraph")
    headings = [row for row in rows if row.node_type == "heading"]
    assert headings and headings[0].original.startswith("# Title")


async def test_save_manual_edit_flags_and_records_history(service):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    rows = await service.load_editor_rows(article_id)
    target = next(row for row in rows if row.node_type == "paragraph")

    await service.save_manual_edit(article_id, target.node_id, "人工改写后的段落。")

    rows_after = await service.load_editor_rows(article_id)
    updated = next(row for row in rows_after if row.node_id == target.node_id)
    assert updated.manually_edited is True
    assert updated.translated == "人工改写后的段落。"

    history = await service.history.list_for_node(article_id, target.node_id)
    assert history and history[-1]["source"] == "manual"


async def test_retranslate_node_updates_translation(service):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    rows = await service.load_editor_rows(article_id)
    target = next(row for row in rows if row.node_type == "paragraph")

    result = await service.retranslate_node(
        article_id, target.node_id,
        provider=MockProvider(), provider_name="mock", model_name="mock",
    )
    assert result.failed_nodes == 0
    rows_after = await service.load_editor_rows(article_id)
    updated = next(row for row in rows_after if row.node_id == target.node_id)
    assert updated.translated  # retranslated (mock marked)


async def test_retranslate_refuses_manually_edited(service):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    rows = await service.load_editor_rows(article_id)
    target = next(row for row in rows if row.node_type == "paragraph")
    await service.save_manual_edit(article_id, target.node_id, "人工内容")

    with pytest.raises(ValueError, match="人工"):
        await service.retranslate_node(
            article_id, target.node_id,
            provider=MockProvider(), provider_name="mock", model_name="mock",
        )


async def test_export_article_writes_output(service, tmp_path):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    out_dir = tmp_path / "export"
    export_result = await service.export_article(article_id, out_dir)
    assert export_result.md_path is not None
    assert export_result.integrity == "ok"
    assert "【MOCK】" in export_result.md_path.read_text(encoding="utf-8")


async def test_delete_article_cleans_up(service):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    article_id = (await service.list_articles())[0].id
    await service.delete_article(article_id)
    assert await service.list_articles() == []
    rows = await service.db.fetch_all(
        "SELECT * FROM document_nodes WHERE article_id = ?", (article_id,)
    )
    assert rows == []


async def test_start_polishing_fulltext_mode_reaches_engine(service):
    class ModeCounter(MockProvider):
        fulltext_calls = 0
        node_calls = 0

        async def complete(self, system, user, *, json_mode=True):
            marker = "【待润色章节全文】\n" if "【待润色章节全文】" in user else None
            if marker:
                ModeCounter.fulltext_calls += 1
                idx = user.find(marker)
                text = user[idx + len(marker):]
                end = text.find("请直接输出")
                return text[:end].strip() if end > 0 else text.strip()
            ModeCounter.node_calls += 1
            marker = "【待润色段落】\n"
            idx = user.find(marker)
            text = user[idx + len(marker):] if idx >= 0 else user
            end = text.find("请直接输出")
            return text[:end].strip() if end > 0 else text.strip()

    provider = ModeCounter()
    result = await service.start_polishing(
        "# 中文标题\n\n第一段的完整内容甲。\n\n第二段的完整内容乙。\n",
        "中文标题", None,
        provider=provider, provider_name="mock", model_name="mock",
        level="deep",
    )
    assert result.failed_nodes == 0
    assert ModeCounter.fulltext_calls >= 1
    assert ModeCounter.node_calls == 0


async def test_editor_rows_exclude_child_nodes(service):
    # 子节点(list_item)不独立成行:重装配只走顶层区间,
    # 子节点行的人工编辑不会进导出——展示层必须与工作单元一致
    from tech_article_translator.models import NodeType

    await service.start_translation(
        "# T\n\n第一段正文内容。\n\n- 列表项甲内容。\n- 列表项乙内容。\n",
        "T", None,
        provider=MockProvider(), provider_name="mock", model_name="mock",
    )
    article_id = (await service.list_articles())[0].id
    rows = await service.load_editor_rows(article_id)
    doc_types = {row.node_type for row in rows}
    assert "list" in doc_types
    assert "list_item" not in doc_types
    assert all(not row.node_type == "list_item" for row in rows)


class _PromptRecorder(MockProvider):
    users = []

    async def translate(self, system, user):
        _PromptRecorder.users.append(user)
        return await super().translate(system, user)

    async def complete(self, system, user, *, json_mode=True):
        _PromptRecorder.users.append(user)
        return await super().complete(system, user, json_mode=False)


async def test_gui_translation_uses_persisted_terminology(service):
    from tech_article_translator.models import TerminologyEntry

    await service.upsert_terminology(
        [TerminologyEntry(id="t-cli-1", source_term="cache line", target_term="缓存行")]
    )
    _PromptRecorder.users = []
    result = await service.start_translation(
        "# Cache\n\nThe cache line is the basic transfer unit.\n",
        "T", None,
        provider=_PromptRecorder(), provider_name="mock", model_name="mock",
    )
    assert result.failed_nodes == 0
    joined = "\n".join(_PromptRecorder.users)
    assert "cache line → 缓存行" in joined  # 库中术语必须进入翻译 prompt


async def test_gui_polish_uses_persisted_terminology(service):
    from tech_article_translator.models import TerminologyEntry

    await service.upsert_terminology(
        [TerminologyEntry(id="t-cli-2", source_term="cache line", target_term="缓存行")]
    )
    _PromptRecorder.users = []
    result = await service.start_polishing(
        "# 缓存\n\n缓存行是内存传输的基本单位,大小为 64 字节。\n",
        "缓存", None,
        provider=_PromptRecorder(), provider_name="mock", model_name="mock",
        level="deep", mode="fulltext",
    )
    assert result.failed_nodes == 0
    joined = "\n".join(_PromptRecorder.users)
    assert "术语表" in joined and "cache line → 缓存行" in joined


async def test_resume_polishing_honors_persisted_mode(service):
    from tech_article_translator.storage.repositories.node_repo import (
        DocumentNodeRepository,
    )

    class CountingPolishProvider(MockProvider):
        def __init__(self):
            super().__init__()
            self.fulltext_calls = 0
            self.node_calls = 0

        async def complete(self, system, user, *, json_mode=True):
            if "【待润色章节全文】" in user:
                self.fulltext_calls += 1
                return "全文"
            self.node_calls += 1
            idx = user.find("【待润色段落】\n")
            text = user[idx + len("【待润色段落】\n"):] if idx >= 0 else user
            end = text.find("请直接输出")
            return text[:end].strip() if end > 0 else text.strip()

    text = "# 中文标题\n\n第一段的完整内容甲。\n\n第二段的完整内容乙。\n"
    provider = CountingPolishProvider()
    await service.start_polishing(
        text, "中文标题", None, provider, "mock", "mock", mode="segment",
    )
    article_id = (await service.list_articles())[0].id

    # 模拟中断:把一个段落重置为未润色
    repo = DocumentNodeRepository(service.db)
    doc_nodes = await repo.load_for_article(article_id)
    target = next(n for n in doc_nodes if n.node_type.value == "paragraph")
    await repo.update_many_translation(article_id, [{
        "node_id": target.node_id,
        "translated_content": None,
        "status": __import__(
            "tech_article_translator.models", fromlist=["NodeTranslationStatus"]
        ).NodeTranslationStatus.PENDING,
    }])

    resume_provider = CountingPolishProvider()
    await service.resume_polishing(
        article_id, resume_provider, "mock", "mock",
    )
    assert resume_provider.fulltext_calls == 0, (
        "segment-mode task must resume in segment mode, not fulltext"
    )
    assert resume_provider.node_calls >= 1


async def test_display_title_cached_until_invalidated(service, monkeypatch):
    await service.start_translation(
        TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock"
    )
    calls = {"count": 0}
    original = service.nodes.load_document

    async def counting(article_id):
        calls["count"] += 1
        return await original(article_id)

    monkeypatch.setattr(service.nodes, "load_document", counting)

    first = await service.list_tasks_with_titles()
    calls_after_first = calls["count"]
    await service.list_tasks_with_titles()
    assert calls["count"] == calls_after_first, "titles must be cached across polls"

    article_id = (await service.list_articles())[0].id
    await service.save_manual_edit(article_id, "n0002", "人工改写标题内容。\n")
    await service.list_tasks_with_titles()
    assert calls["count"] > calls_after_first, "manual edits must invalidate the cache"
    titles = dict()
    assert first


async def test_resume_translation_honors_persisted_style(service):
    from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository

    systems = []

    class StyleRecordingProvider(MockProvider):
        async def translate(self, system, user):
            systems.append(system)
            return await super().translate(system, user)

    await service.start_translation(
        TEXT, "T", None,
        provider=StyleRecordingProvider(), provider_name="mock", model_name="mock",
        style="natural",
    )
    article_id = (await service.list_articles())[0].id
    systems.clear()

    # 模拟中断:把一个 chunk 重置为待翻译
    chunks = await ChunkRepository(service.db).load_for_article(article_id)
    victim = next(c for c in chunks if any(s.kind == "text" for s in c.segments))
    victim.translation_status = __import__(
        "tech_article_translator.models", fromlist=["ChunkStatus"]
    ).ChunkStatus.PENDING
    await ChunkRepository(service.db).update_chunk(victim)

    await service.resume_translation(
        article_id,
        provider=StyleRecordingProvider(), provider_name="mock", model_name="mock",
    )
    assert systems, "resume should retranslate the reset chunk"
    assert any("自然流畅" in s for s in systems), (
        "resumed chunks must keep the task's original style, not default professional"
    )


class TestUrlLedgerIntegration:
    async def _service(self, tmp_path):
        from tech_article_translator.resources.url_ledger import UrlLedger

        db = Database(tmp_path / "ledger.sqlite3")
        service = AppService(db, url_ledger=UrlLedger(tmp_path / "url_history.tsv"))
        await service.ensure_schema()
        return service

    async def test_completed_translation_records_url(self, tmp_path):
        service = await self._service(tmp_path)
        try:
            await service.start_translation(
                TEXT, "T", None,
                provider=MockProvider(), provider_name="mock", model_name="mock",
                source_url="https://example.com/post/?utm_source=rss",
            )
            assert service.url_ledger.contains("https://example.com/post")
        finally:
            await service.close()

    async def test_failed_translation_not_recorded(self, tmp_path):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
        from tech_article_translator.storage.database import Database
        from tech_article_translator.resources.url_ledger import UrlLedger

        class AlwaysAuth(MockProvider):
            async def translate(self, system, user):
                raise ProviderError(ProviderErrorKind.AUTH, "bad key")

        db = Database(tmp_path / "ledger2.sqlite3")
        service = AppService(db, url_ledger=UrlLedger(tmp_path / "url_history.tsv"))
        await service.ensure_schema()
        try:
            await service.start_translation(
                TEXT, "T", None,
                provider=AlwaysAuth(), provider_name="mock", model_name="mock",
                source_url="https://example.com/fail",
            )
            assert service.url_ledger.load() == []
        finally:
            await service.close()

    async def test_completed_polishing_records_url(self, tmp_path):
        service = await self._service(tmp_path)
        try:
            await service.start_polishing(
                "中文标题\n\n中文段落内容完整。",
                "中文标题", None, MockProvider(), "mock", "mock",
                source_url="https://example.com/cn",
            )
            assert service.url_ledger.contains("https://example.com/cn")
        finally:
            await service.close()

    async def test_check_duplicate_consults_ledger_and_manual_delete_unblocks(self, tmp_path):
        service = await self._service(tmp_path)
        try:
            service.url_ledger.record("https://example.com/x")
            hit = await service.check_duplicate("https://example.com/x/?utm_source=a")
            assert hit is not None and "example.com/x" in hit["article_id"]
            service.url_ledger.path.write_text("# 清空\n", encoding="utf-8")
            assert await service.check_duplicate("https://example.com/x") is None
        finally:
            await service.close()


class TestDuplicateFallbackSemantics:
    async def test_existing_ledger_file_disables_db_fallback(self, tmp_path):
        """台账文件一旦存在即为唯一权威:即使 DB 里有完成记录,
        删行也必须放行(否则"删除该行后重试"的承诺失效)。"""
        from tech_article_translator.resources.url_ledger import UrlLedger
        from tech_article_translator.storage.database import Database

        db = Database(tmp_path / "fb.sqlite3")
        service = AppService(db, url_ledger=UrlLedger(tmp_path / "url_history.tsv"))
        await service.ensure_schema()
        try:
            await service.start_polishing(
                "中文标题\n\n中文段落内容完整。", "中文标题", None,
                MockProvider(), "mock", "mock",
                source_url="https://example.com/x",
            )
            assert service.url_ledger.path.exists()
            service.url_ledger.path.write_text("# 手动清空\n", encoding="utf-8")
            assert await service.check_duplicate("https://example.com/x") is None
        finally:
            await service.close()

    async def test_db_fallback_before_ledger_file_exists(self, tmp_path):
        """台账文件尚未建立(升级前的旧库):DB 兜底仍拦截历史 URL。"""
        from tech_article_translator.resources.url_ledger import UrlLedger
        from tech_article_translator.storage.database import Database

        db = Database(tmp_path / "fb2.sqlite3")
        service = AppService(db, url_ledger=UrlLedger(tmp_path / "none.tsv"))
        await service.ensure_schema()
        try:
            await service.start_polishing(
                "中文标题\n\n中文段落内容完整。", "中文标题", None,
                MockProvider(), "mock", "mock",
                source_url="https://example.com/legacy",
            )
            service.url_ledger.path.unlink()
            hit = await service.check_duplicate("https://example.com/legacy")
            assert hit is not None, "legacy DB rows must still block before the file exists"
        finally:
            await service.close()


class TestResumeTypeGuard:
    async def test_resume_translation_rejects_polish_article(self, tmp_path):
        from tech_article_translator.resources.url_ledger import UrlLedger

        db = Database(tmp_path / "guard.sqlite3")
        service = AppService(db, url_ledger=UrlLedger(tmp_path / "url_history.tsv"))
        await service.ensure_schema()
        try:
            await service.start_polishing(
                "中文标题\n\n中文段落内容完整。", "中文标题", None,
                MockProvider(), "mock", "mock",
            )
            article_id = (await service.list_articles())[0].id
            with pytest.raises(ValueError, match="润色"):
                await service.resume_translation(article_id, MockProvider(), "mock", "mock")
        finally:
            await service.close()

    async def test_resume_polishing_rejects_translation_article(self, service):
        await service.start_translation(
            TEXT, "T", None, provider=MockProvider(), provider_name="mock", model_name="mock",
        )
        article_id = (await service.list_articles())[0].id
        with pytest.raises(ValueError, match="翻译"):
            await service.resume_polishing(article_id, MockProvider(), "mock", "mock")
