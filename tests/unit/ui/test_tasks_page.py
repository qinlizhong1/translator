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
