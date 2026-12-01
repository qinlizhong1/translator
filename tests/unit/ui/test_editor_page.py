import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.pages.editor_page import EditorPage  # noqa: E402
from tech_article_translator.ui.services import EditorRow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def row(node_id, original, translated="", status="completed", manual=False, issues="", chapter="ch000"):
    return EditorRow(
        node_id=node_id, node_type="paragraph", chapter_id=chapter,
        chapter_title="Intro" if chapter == "ch000" else "Deep",
        original=original, translated=translated, status=status,
        manually_edited=manual, issues=issues,
    )


class FakeService:
    def __init__(self, rows):
        self.rows = rows
        self.saves = []
        self.retrans = []
        self.exports = []

    async def load_editor_rows(self, article_id):
        return self.rows

    async def save_manual_edit(self, article_id, node_id, text):
        self.saves.append((article_id, node_id, text))

    async def retranslate_node(self, article_id, node_id, **kwargs):
        self.retrans.append(node_id)
        from tech_article_translator.models import ChunkStatus
        from tech_article_translator.translation.translation_engine import (
            ChunkOutcome,
            EngineResult,
        )
        return EngineResult(
            outcomes=[ChunkOutcome(node_id, ChunkStatus.COMPLETED, 1)]
        )

    async def provider_hint(self, article_id):
        return "mock"

    async def export_article(self, article_id, out_dir):
        from tech_article_translator.export import ExportResult as ER
        from pathlib import Path

        self.exports.append((article_id, Path(out_dir)))
        return ER(Path(out_dir) / "article.md", Path(out_dir) / "report.json", {}, "ok")


def make_page(qtbot, service):
    page = EditorPage(service, bridge=None)
    qtbot.addWidget(page)
    return page


def test_open_article_renders_rows_with_flags(qtbot):
    service = FakeService([
        row("n1", "Alpha text", "甲"),
        row("n2", "Beta text", "", status="failed", issues="boom"),
        row("n3", "Gamma text", "丙(人工)", manual=True),
    ])
    page = make_page(qtbot, service)
    page.open_article("a-1")
    page._render(service.rows)

    assert len(page.row_widgets) == 3
    assert page.row_widgets["n2"].issues_label.text() != ""  # failed shows issue
    assert not page.row_widgets["n3"].retranslate_button.isEnabled()  # manual blocked
    assert page.row_widgets["n1"].retranslate_button.isEnabled()


def test_save_only_changed_rows(qtbot):
    service = FakeService([
        row("n1", "Alpha", "甲"),
        row("n2", "Beta", "乙"),
    ])
    page = make_page(qtbot, service)
    page.open_article("a-1")
    page._render(service.rows)

    page.row_widgets["n2"].translated_edit.setPlainText("乙(改)")
    page._save_all()

    assert service.saves == [("a-1", "n2", "乙(改)")]


def test_retranslate_button_calls_service(qtbot):
    service = FakeService([row("n1", "Alpha", "甲")])
    page = make_page(qtbot, service)
    page.open_article("a-1")
    page._render(service.rows)
    page.row_widgets["n1"].retranslate_button.click()
    assert service.retrans == ["n1"]


def test_export_uses_selected_directory(qtbot, tmp_path, monkeypatch):
    service = FakeService([row("n1", "Alpha", "甲")])
    page = make_page(qtbot, service)
    page.open_article("a-1")
    page._render(service.rows)

    monkeypatch.setattr(
        "tech_article_translator.ui.pages.editor_page.QFileDialog.getExistingDirectory",
        lambda *a, **k: str(tmp_path),
    )
    page.export_button.click()
    assert service.exports == [("a-1", tmp_path)]


def test_chapter_filter(qtbot):
    service = FakeService([
        row("n1", "A", "甲", chapter="ch000"),
        row("n2", "B", "乙", chapter="ch001"),
    ])
    page = make_page(qtbot, service)
    page.open_article("a-1")
    page._render(service.rows)
    page.chapter_list.setCurrentRow(2)  # 0=全部, 1=ch000, 2=ch001
    visible = [nid for nid, w in page.row_widgets.items() if w.isVisibleTo(page.rows_container)]
    assert visible == ["n2"]


class TestRetranslateProviderWiring:
    def test_retranslate_uses_settings_merged_provider(self, qtbot, monkeypatch):
        """重译必须像任务恢复一样合并模型配置页设置,否则自定义 provider
        直接报缺 Base URL、deepseek/glm 忽略页面保存的模型。"""
        from tech_article_translator.ui.pages import editor_page
        from tech_article_translator.ui.pages.new_translation_page import (
            NewTranslationPage,
        )

        captured = {}
        original = NewTranslationPage._build_provider

        def spy(name, db_path=None, model=None):
            captured["name"] = name
            captured["db_path"] = db_path
            return original(name)

        monkeypatch.setattr(NewTranslationPage, "_build_provider", staticmethod(spy))

        class DbHolder:
            db_path = "/tmp/editor-test.sqlite3"

        service = FakeService([row("n0001", "original text")])
        service.db = DbHolder()
        page = EditorPage(service, bridge=None)
        qtbot.addWidget(page)
        page.open_article("a-1")
        page.request_retranslate("n0001")
        assert captured["name"] == "mock"
        assert captured["db_path"] == "/tmp/editor-test.sqlite3"


class TestChapterFilter:
    def test_filter_targets_chapter_id_not_title(self, qtbot):
        """多个无标题章节(常见:首个标题前的引言)按标题过滤会折叠,
        必须按 chapter_id 过滤。"""
        rows = [
            EditorRow(
                node_id="n1", node_type="paragraph", chapter_id="ch000",
                chapter_title="", original="intro", translated="引言",
                status="completed", manually_edited=False,
            ),
            EditorRow(
                node_id="n2", node_type="paragraph", chapter_id="ch001",
                chapter_title="", original="body", translated="正文",
                status="completed", manually_edited=False,
            ),
        ]
        service = FakeService(rows)
        page = EditorPage(service, bridge=None)
        qtbot.addWidget(page)
        page.open_article("a-filter")
        assert page.chapter_list.count() == 3  # 全部章节 + 两个无标题章节
        page.chapter_list.setCurrentRow(2)  # 第二个无标题章节(ch001)
        hidden = {
            node_id: widget.isHidden() for node_id, widget in page.row_widgets.items()
        }
        assert hidden == {"n1": True, "n2": False}, hidden


class TestRetranslateModelHint:
    def test_retranslate_uses_recorded_model(self, qtbot, monkeypatch):
        from tech_article_translator.ui.pages import editor_page

        captured = {}
        original = editor_page.build_provider_by_name

        def spy(name, db_path=None, model=None):
            captured["model"] = model
            return original(name, db_path=db_path)

        monkeypatch.setattr(editor_page, "build_provider_by_name", spy)

        service = FakeService([row("n0001", "original text")])
        service.provider_model_hint = None  # replaced below

        async def model_hint(article_id):
            return "deepseek-v4-pro"

        service.provider_model_hint = model_hint
        page = EditorPage(service, bridge=None)
        qtbot.addWidget(page)
        page.open_article("a-1")
        page.request_retranslate("n0001")
        assert captured["model"] == "deepseek-v4-pro"
