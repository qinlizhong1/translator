import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.ui.pages.tasks_page import TasksPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeBridge:
    def __init__(self):
        self.submissions = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append((factory, on_done, on_error))


class FakeService:
    def __init__(self, tasks=None, chunks=None):
        self.tasks = tasks or []
        self.chunks = chunks or []
        self.cancel_calls = []
        self.resume_calls = []

    async def list_tasks(self, limit=20):
        return self.tasks

    async def get_task(self, task_id):
        return next((t for t in self.tasks if t.id == task_id), None)

    async def cancel_task(self, task_id):
        self.cancel_calls.append(task_id)

    async def cancel_active(self):
        self.cancel_calls.append("active")

    async def resume_translation(self, article_id, **kwargs):
        self.resume_calls.append(article_id)

    async def load_chunk_summaries(self, article_id):
        return self.chunks


def make_task(status=TranslationTaskStatus.TRANSLATING, progress=0.5):
    return TranslationTaskRecord(
        id="task-1", article_id="a-1", provider="mock", model="mock",
        status=status, total_chunks=4, completed_chunks=2, progress=progress,
    )


def make_page(qtbot, service=None):
    service = service or FakeService(tasks=[make_task()])
    bridge = FakeBridge()
    page = TasksPage(service, bridge)
    qtbot.addWidget(page)
    return page, service, bridge


def test_refresh_renders_task_and_progress(qtbot):
    page, _, _ = make_page(qtbot)
    page.refresh()
    assert page.task_table.rowCount() == 1
    assert page.progress_bar.value() == 50


def test_pause_submits_cancel(qtbot):
    page, service, bridge = make_page(qtbot)
    page.refresh()
    page.pause_button.click()
    import asyncio

    cancel_factories = [
        (factory, done)
        for factory, done, _ in bridge.submissions
        if done is not None and "cancel_active" in getattr(factory, "__qualname__", "")
    ]
    # simpler: execute every submitted factory — cancel side effect must fire
    for factory, done, _err in bridge.submissions:
        result = asyncio.run(factory())
        if done is not None and result is not None:
            done(result)
    assert "active" in service.cancel_calls


def test_resume_submits_resume(qtbot):
    page, service, bridge = make_page(qtbot)
    page.refresh()
    page.resume_button.click()
    import asyncio

    for factory, done, _err in bridge.submissions:
        result = asyncio.run(factory())
        if done is not None and result is not None:
            done(result)
    assert service.resume_calls == ["a-1"]


def test_cancel_marks_task_cancelled(qtbot):
    page, service, bridge = make_page(qtbot)
    page.refresh()
    page.cancel_button.click()
    import asyncio

    for factory, done, _err in bridge.submissions:
        result = asyncio.run(factory())
        if done is not None and result is not None:
            done(result)
    assert "active" in service.cancel_calls and "task-1" in service.cancel_calls


def test_chunk_summary_rendered(qtbot):
    from tech_article_translator.models import ChunkStatus, TranslationChunk

    chunk = TranslationChunk(
        chunk_id="c001", article_id="a-1", chapter_id="ch000", sequence=1,
        source_node_ids=["n1"], source_text="hello",
        translation_status=ChunkStatus.COMPLETED, retry_count=2,
        error_message="boom",
    )
    chunk.article_id = "a-1"
    page, service, bridge = make_page(qtbot, FakeService(tasks=[make_task()], chunks=[chunk]))
    page.refresh()
    import asyncio

    for factory, done, _err in bridge.submissions:
        result = asyncio.run(factory())
        if done is not None and result is not None:
            done(result)
    assert page.chunk_table.rowCount() == 1
    assert "completed" in page.chunk_table.item(0, 1).text()


class TestSelectionSurvivesRefresh:
    def test_user_selection_survives_periodic_refresh(self, qtbot):
        t1 = make_task()
        t2 = make_task()
        t2.id = "task-2"
        t2.article_id = "a-2"
        t2.progress = 0.75
        service = FakeService(tasks=[t1, t2])
        page, _, _ = make_page(qtbot, service)
        page.refresh()

        # 用户点击第二行
        page.task_table.cellClicked.emit(1, 0)
        page._select_task(t2)
        assert page.selected_task.id == "task-2"

        # 1 秒定时器触发刷新:选中不能丢、详情不能跳回第一条
        page.refresh()
        assert page.task_table.currentRow() == 1
        assert page.selected_task.id == "task-2"
        assert page.progress_bar.value() == 75

    def test_first_load_still_defaults_to_first_task(self, qtbot):
        service = FakeService(tasks=[make_task()])
        page, _, _ = make_page(qtbot, service)
        page.refresh()
        assert page.task_table.currentRow() == 0
        assert page.selected_task is not None


class TestDeleteViaService:
    def test_delete_selected_uses_service_not_sqlite(self, qtbot, monkeypatch):
        import asyncio

        service = FakeService(tasks=[make_task()])
        page, service, bridge = make_page(qtbot, service)
        page.refresh()
        page.task_table.selectRow(0)

        monkeypatch.setattr("sqlite3.connect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not touch sqlite3 directly")))
        from PySide6.QtWidgets import QMessageBox
        monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))

        service.deleted = []

        async def delete_task(task_id):
            service.deleted.append(task_id)

        service.delete_task = delete_task
        page.delete_button.click()

        for factory, done, _err in bridge.submissions:
            result = asyncio.run(factory())
            if done is not None and result is not None:
                done(result)
        assert service.deleted == ["task-1"]

    def test_delete_completed_uses_service(self, qtbot, monkeypatch):
        import asyncio

        page, service, bridge = make_page(qtbot)
        from PySide6.QtWidgets import QMessageBox
        monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))

        async def delete_completed_tasks():
            return 3

        service.delete_completed_tasks = delete_completed_tasks
        page.delete_all_button.click()

        for factory, done, _err in bridge.submissions:
            result = asyncio.run(factory())
            if done is not None and result is not None:
                done(result)


class TestResumeUsesRecordedModel:
    def test_resume_builds_provider_with_task_model(self, qtbot, monkeypatch):
        from tech_article_translator.models.task import TranslationTaskRecord
        from tech_article_translator.ui.pages.new_translation_page import (
            NewTranslationPage,
        )
        from tech_article_translator.ui.pages.tasks_page import TasksPage

        captured = {}
        original = NewTranslationPage._build_provider

        def spy(name, db_path=None, model=None):
            captured["name"] = name
            captured["model"] = model
            return original(name, db_path=db_path)

        monkeypatch.setattr(NewTranslationPage, "_build_provider", staticmethod(spy))

        class FakeService:
            class db:
                db_path = "/tmp/x.sqlite3"

            async def resume_translation(self, article_id, **kwargs):
                return "resumed"

        record = TranslationTaskRecord(
            id="task-m", article_id="a-m", provider="deepseek",
            model="deepseek-v4-pro",
        )
        class CapturingBridge:
            def __init__(self):
                self.submissions = []

            def submit(self, factory, on_done=None, on_error=None):
                self.submissions.append(factory)

        import asyncio

        bridge = CapturingBridge()
        page = TasksPage(FakeService(), bridge)
        qtbot.addWidget(page)
        page.selected_task = record
        page._resume()
        asyncio.run(bridge.submissions[-1]())
        assert captured["name"] == "deepseek"
        assert captured["model"] == "deepseek-v4-pro", (
            "resume must keep the model the task was started with"
        )
