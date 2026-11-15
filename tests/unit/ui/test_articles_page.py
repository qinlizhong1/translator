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


class FakeDirService(FakeService):
    def __init__(self, articles, dirs):
        super().__init__(articles)
        self.dirs = dirs

    async def list_articles_with_dirs(self):
        return [(a, self.dirs.get(a.id)) for a in self.articles]


class TestOutputDirColumn:
    def test_dir_column_rendered(self, qtbot):
        service = FakeDirService([make_article("a-1", "缓存")], {"a-1": "/tmp/out-x"})
        page = ArticlesPage(service, bridge=None)
        qtbot.addWidget(page)
        page.refresh()
        assert page.table.columnCount() == 5
        assert page.table.item(0, 4).text() == "/tmp/out-x"
        assert page._dirs["a-1"] == "/tmp/out-x"

    def test_clicking_dir_cell_opens_finder(self, qtbot, monkeypatch, tmp_path):
        (tmp_path / "sub").mkdir()
        target = str(tmp_path / "sub")
        opened = []
        monkeypatch.setattr(
            "tech_article_translator.ui.pages.articles_page.QDesktopServices.openUrl",
            lambda url: opened.append(url.toString()),
        )
        service = FakeDirService([make_article("a-1", "缓存")], {"a-1": target})
        page = ArticlesPage(service, bridge=None)
        qtbot.addWidget(page)
        page.refresh()
        page.table.cellClicked.emit(0, 4)
        assert opened and opened[0] == ("file://" + target)

    def test_clicking_dir_without_dir_notifies(self, qtbot, monkeypatch):
        opened = []
        monkeypatch.setattr(
            "tech_article_translator.ui.pages.articles_page.QDesktopServices.openUrl",
            lambda url: opened.append(url),
        )
        service = FakeDirService([make_article("a-1", "缓存")], {})
        page = ArticlesPage(service, bridge=None)
        qtbot.addWidget(page)
        page.refresh()
        page.table.cellClicked.emit(0, 4)
        assert opened == []


@pytest.fixture
def monkeypatch_chdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


class TestRelativeDirPath:
    def test_relative_dir_resolved_to_absolute_before_open(self, qtbot, monkeypatch, monkeypatch_chdir):
        opened = []
        monkeypatch.setattr(
            "tech_article_translator.ui.pages.articles_page.QDesktopServices.openUrl",
            lambda url: opened.append(url.toString()),
        )
        monkeypatch.setattr(
            "tech_article_translator.ui.pages.articles_page.Path.is_dir",
            lambda self: True,
        )
        service = FakeDirService([make_article("a-1", "缓存")], {"a-1": "data/exports"})
        page = ArticlesPage(service, bridge=None)
        qtbot.addWidget(page)
        page.refresh()
        page.table.cellClicked.emit(0, 4)
        assert opened and opened[0].startswith("file:///") and "data/exports" in opened[0]
