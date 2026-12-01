import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.pages.url_ledger_page import UrlLedgerPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeCompleted:
    def __init__(self, code):
        self.returncode = code


class FakeBridge:
    def __init__(self):
        self.submissions = []
        self.dones = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append(factory)
        self.dones.append(on_done)


class FakeService:
    def __init__(self, tmp_path):
        from tech_article_translator.resources.url_ledger import UrlLedger

        self.url_ledger = UrlLedger(tmp_path / "url_history.tsv")

    async def get_url_ledger_text(self):
        if not self.url_ledger.path.exists():
            return "(文件尚未创建,点击\"在编辑器中打开\"会创建它)\n"
        return self.url_ledger.path.read_text(encoding="utf-8")


class TestUrlLedgerPage:
    def _page(self, qtbot, tmp_path):
        service = FakeService(tmp_path)
        bridge = FakeBridge()
        page = UrlLedgerPage(service, bridge)
        qtbot.addWidget(page)
        return page, service, bridge

    def test_shows_absolute_path(self, qtbot, tmp_path):
        page, _, _ = self._page(qtbot, tmp_path)
        assert str(tmp_path / "url_history.tsv") in page.path_label.text()

    def test_open_button_opens_with_coteditor(self, qtbot, tmp_path, monkeypatch):
        import tech_article_translator.ui.pages.url_ledger_page as page_module

        commands = []
        monkeypatch.setattr(
            page_module.subprocess,
            "run",
            lambda cmd, **kw: commands.append(cmd) or _FakeCompleted(0),
        )
        page, service, _ = self._page(qtbot, tmp_path)
        page.open_button.click()
        assert service.url_ledger.path.exists(), "打开前必须先创建文件"
        assert commands, "must invoke the system open command"
        assert "CotEditor" in commands[0]
        assert str(service.url_ledger.path) in commands[0]

    def test_open_falls_back_to_default_app_without_coteditor(
        self, qtbot, tmp_path, monkeypatch
    ):
        import tech_article_translator.ui.pages.url_ledger_page as page_module
        from PySide6.QtGui import QDesktopServices

        monkeypatch.setattr(
            page_module.subprocess, "run", lambda cmd, **kw: _FakeCompleted(1)
        )
        opened = []
        monkeypatch.setattr(
            QDesktopServices,
            "openUrl",
            staticmethod(lambda url: opened.append(url.toString())),
        )
        notified = []
        page, service, _ = self._page(qtbot, tmp_path)
        page.notify.connect(notified.append)
        page.open_button.click()
        assert opened and str(service.url_ledger.path) in opened[0]
        assert any("CotEditor" in message for message in notified)

    def test_preview_refreshes_via_bridge(self, qtbot, tmp_path):
        import asyncio

        page, service, bridge = self._page(qtbot, tmp_path)
        service.url_ledger.ensure_file()
        service.url_ledger.record("https://example.com/a")
        bridge.dones[-1](asyncio.run(bridge.submissions[-1]()))
        assert "https://example.com/a" in page.preview.toPlainText()


class TestDuplicateDialog:
    def test_build_duplicate_box_content(self, qtbot, tmp_path):
        from PySide6.QtWidgets import QMessageBox
        from tech_article_translator.ui.pages.url_ledger_page import (
            build_duplicate_box,
        )

        service = FakeService(tmp_path)
        bridge = FakeBridge()
        page = UrlLedgerPage(service, bridge)
        qtbot.addWidget(page)
        box, open_button = build_duplicate_box(page, "https://example.com/a")
        assert "已处理过" in box.text()
        assert "https://example.com/a" in box.text()
        assert box.icon() == QMessageBox.Warning
        buttons_text = " ".join(b.text() for b in box.buttons())
        assert "打开 URL 记录文件" in buttons_text and "知道了" in buttons_text
        assert open_button is not None
