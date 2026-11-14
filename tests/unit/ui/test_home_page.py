import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.storage.database import Database
from tech_article_translator.ui.pages.home_page import HomePage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    def __init__(self, tasks):
        self._tasks = tasks
        self.resume_calls = []

    async def list_tasks(self, limit=20):
        return self._tasks

    async def resume_translation(self, article_id, **kwargs):
        self.resume_calls.append(article_id)


def make_task(task_id, status, progress, article_id="a-1"):
    return TranslationTaskRecord(
        id=task_id,
        article_id=article_id,
        provider="mock",
        model="mock",
        status=status,
        total_chunks=4,
        completed_chunks=int(progress * 4),
        progress=progress,
    )


def test_home_lists_tasks_with_status_labels(qapp, tmp_path, qtbot):
    service = FakeService([
        make_task("t1", TranslationTaskStatus.COMPLETED, 1.0),
        make_task("t2", TranslationTaskStatus.FAILED, 0.5),
    ])
    page = HomePage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()

    assert page.task_table.rowCount() == 2
    first_status = page.task_table.item(0, 1).text()
    second_status = page.task_table.item(1, 1).text()
    assert "已完成" in first_status
    assert "失败" in second_status
    assert "50%" in page.task_table.item(1, 2).text()


def test_home_new_translation_emits_navigate(qapp, qtbot):
    page = HomePage(FakeService([]), bridge=None)
    qtbot.addWidget(page)
    with qtbot.waitSignal(page.navigate, timeout=1000) as blocker:
        page.new_button.click()
    assert blocker.args == ["new_translation"]
