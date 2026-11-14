import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.models import Article, compute_content_hash  # noqa: E402
from tech_article_translator.ui.pages.articles_page import ArticlesPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def make_article(article_id, title, status="completed"):
    return Article(
        id=article_id,
        title=title,
        source_type="markdown",
        original_content=f"# {title}\n\nbody {article_id}\n",
        original_content_hash=compute_content_hash(f"{article_id}"),
        status=status,
    )


class FakeService:
    def __init__(self, articles):
        self.articles = articles
        self.deleted = []

    async def list_articles(self):
        return self.articles

    async def delete_article(self, article_id):
        self.deleted.append(article_id)


def test_articles_rendered(qtbot):
    page = ArticlesPage(FakeService([make_article("a-1", "缓存"), make_article("a-2", "线程")]), bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    assert page.table.rowCount() == 2
    assert page.table.item(0, 0).text() == "缓存"


def test_double_click_requests_editor(qtbot):
    service = FakeService([make_article("a-1", "缓存")])
    page = ArticlesPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    with qtbot.waitSignal(page.open_requested, timeout=1000) as blocker:
        page.table.cellDoubleClicked.emit(0, 0)
    assert blocker.args == ["a-1"]


def test_delete_with_confirmation(qtbot, monkeypatch):
    service = FakeService([make_article("a-1", "缓存")])
    page = ArticlesPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    page.table.selectRow(0)
    monkeypatch.setattr(
        "tech_article_translator.ui.pages.articles_page.QMessageBox.question",
        lambda *a, **k: 16384,  # QMessageBox.Yes
    )
    page.delete_button.click()
    assert service.deleted == ["a-1"]
