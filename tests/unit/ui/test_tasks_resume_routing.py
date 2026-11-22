import asyncio
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.pages.tasks_page import TasksPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeTask:
    def __init__(self, task_type="polishing", provider="mock"):
        self.id = "polish-1"
        self.article_id = "p-abc"
        self.provider = provider
        self.model = "mock"
        self.task_type = task_type
        self.progress = 0.5
        self.status_value = "translating"
        self.status = type("S", (), {"value": "translating"})()


class FakeService:
    def __init__(self, task):
        self.task = task
        self.resumed_polishing = None
        self.resumed_translation = None

    async def resume_polishing(self, article_id, **kwargs):
        self.resumed_polishing = article_id

    async def resume_translation(self, article_id, **kwargs):
        self.resumed_translation = article_id


class FakeBridge:
    def __init__(self):
        self.submitted = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submitted.append(factory)


def make_page(task):
    service = FakeService(task)
    page = TasksPage(service, FakeBridge())
    page.selected_task = task
    return service, page


def test_resume_routes_polishing_task_to_resume_polishing(qtbot):
    service, page = make_page(FakeTask("polishing"))
    qtbot.addWidget(page)
    page._resume()
    assert len(page.bridge.submitted) == 1
    asyncio.run(page.bridge.submitted[0]())
    assert service.resumed_polishing == "p-abc"
    assert service.resumed_translation is None


def test_resume_routes_translation_task_to_resume_translation(qtbot):
    service, page = make_page(FakeTask("translation"))
    qtbot.addWidget(page)
    page._resume()
    asyncio.run(page.bridge.submitted[0]())
    assert service.resumed_translation == "p-abc"
    assert service.resumed_polishing is None
