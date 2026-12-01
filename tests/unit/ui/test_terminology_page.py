import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.models import TerminologyEntry  # noqa: E402
from tech_article_translator.ui.pages.terminology_page import TerminologyPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    def __init__(self):
        self.entries = [
            TerminologyEntry(id="t1", source_term="Cache", target_term="缓存"),
            TerminologyEntry(id="t2", source_term="Thread", target_term="线程", priority=2),
        ]
        self.upserts = []
        self.deletes = []
        self.imported = []
        self.exported = []

    async def list_terminology(self):
        return self.entries

    async def upsert_terminology(self, entries):
        self.upserts.append(entries)
        self.entries.extend(entries)

    async def delete_terminology(self, entry_id):
        self.deletes.append(entry_id)

    async def import_terminology_csv(self, path):
        self.imported.append(path)
        self.entries.append(
            TerminologyEntry(id="csv-1", source_term="Imported", target_term="已导入")
        )
        return 1

    async def export_terminology_csv(self, path):
        self.exported.append(path)
        return len(self.entries)

    async def detect_conflicts(self):
        return [("Cache/缓存", "Cache/高速缓存")]


def test_load_renders_rows(qtbot):
    service = FakeService()
    page = TerminologyPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    assert page.table.rowCount() == 2
    assert page.table.item(0, 0).text() == "Cache"


def test_add_row_then_save(qtbot):
    service = FakeService()
    page = TerminologyPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    page.add_button.click()
    # one new empty row appended for editing
    assert page.table.rowCount() == 3
    page.table.item(page.table.rowCount() - 1, 0).setText("New")
    page.table.item(page.table.rowCount() - 1, 1).setText("新增")
    page._save_changed_rows()
    assert service.upserts and service.upserts[0][0].source_term == "New"


def test_delete_selected(qtbot):
    service = FakeService()
    page = TerminologyPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    page.table.selectRow(0)
    page.delete_button.click()
    assert service.deletes == ["t1"]


def test_conflict_button_reports(qtbot):
    service = FakeService()
    page = TerminologyPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()
    page.conflict_button.click()
    assert "Cache" in page.conflict_label.text()


def test_csv_roundtrip_buttons(qtbot, tmp_path, monkeypatch):
    service = FakeService()
    page = TerminologyPage(service, bridge=None)
    qtbot.addWidget(page)
    page.refresh()

    csv_path = tmp_path / "terms.csv"
    monkeypatch.setattr(
        "tech_article_translator.ui.pages.terminology_page.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(csv_path), ""),
    )
    page.export_button.click()
    assert service.exported == [str(csv_path)]

    monkeypatch.setattr(
        "tech_article_translator.ui.pages.terminology_page.QFileDialog.getOpenFileName",
        lambda *a, **k: (str(csv_path), ""),
    )
    page.import_button.click()
    assert service.imported == [str(csv_path)]
    assert page.table.rowCount() == 3  # reloaded with imported entry


class TestSaveWiring:
    def _page(self, qtbot):
        service = FakeService()
        page = TerminologyPage(service, bridge=None)
        qtbot.addWidget(page)
        page.refresh()
        return page, service

    def test_save_button_exists_and_saves_edits(self, qtbot):
        page, service = self._page(qtbot)
        page.add_button.click()
        last = page.table.rowCount() - 1
        page.table.item(last, 0).setText("New")
        page.table.item(last, 1).setText("新增")
        page.save_button.click()
        assert service.upserts and service.upserts[0][0].source_term == "New"

    def test_save_reads_scope_domain_priority_columns(self, qtbot):
        page, service = self._page(qtbot)
        page.add_button.click()
        last = page.table.rowCount() - 1
        page.table.item(last, 0).setText("Cache Line")
        page.table.item(last, 1).setText("缓存行")
        page.table.item(last, 2).setText("domain")
        page.table.item(last, 3).setText("arch")
        page.table.item(last, 4).setText("5")
        page.save_button.click()
        entry = service.upserts[0][0]
        assert entry.scope.value == "domain"
        assert entry.domain == "arch"
        assert entry.priority == 5

    def test_same_source_different_scope_gets_distinct_ids(self, qtbot):
        page, service = self._page(qtbot)
        for scope in ("global", "domain"):
            page.add_button.click()
            last = page.table.rowCount() - 1
            page.table.item(last, 0).setText("Cache")
            page.table.item(last, 1).setText(f"译名{scope}")
            page.table.item(last, 2).setText(scope)
            page.table.item(last, 3).setText("arch" if scope == "domain" else "")
        page.save_button.click()
        entries = service.upserts[0]
        assert len(entries) == 2
        ids = [entry.id for entry in entries]
        assert len(set(ids)) == 2, f"ids must be unique to avoid PK collision: {ids}"
