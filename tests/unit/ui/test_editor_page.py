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
        return ER(Path(out_dir) / "article.zh-CN.md", Path(out_dir) / "report.json", {}, "ok")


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
