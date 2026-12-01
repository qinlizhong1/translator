import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.pages.polish_page import POLISH_MODE_MAP, PolishPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    async def get_setting(self, key, default=None):
        return default


def test_polish_page_has_mode_combo_default_fulltext(qtbot):
    page = PolishPage(FakeService(), bridge=None)
    qtbot.addWidget(page)
    assert list(POLISH_MODE_MAP) == ["全文深度润色", "逐段润色"]
    assert page.polish_mode_combo.currentText() == "全文深度润色"
    assert (
        page.polish_mode_combo.count() == 2
    )


class FakeBridge:
    def __init__(self):
        self.submissions = []
        self.dones = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append(factory)
        self.dones.append(on_done)


class RecordingService:
    def __init__(self):
        self.calls = []

    async def get_setting(self, key, default=None):
        return default

    async def set_setting(self, key, value):
        pass

    async def start_polishing(self, **kwargs):
        self.calls.append(kwargs)
        return "polish-result"


class TestHtmlConversion:
    HTML = (
        "<html><body><h1>缓存指南</h1><p>缓存可以降低访问延迟,提升整机性能。</p>"
        "</body></html>"
    )

    def _html_file(self, tmp_path):
        path = tmp_path / "art.html"
        path.write_text(self.HTML, encoding="utf-8")
        return str(path)

    def test_collect_html_returns_raw_without_converting(self, qtbot, tmp_path):
        page = PolishPage(RecordingService(), bridge=None)
        qtbot.addWidget(page)
        page.selected_path = self._html_file(tmp_path)
        text, title, is_html = page._collect_text()
        assert is_html is True
        assert "<h1>缓存指南</h1>" in text
        assert title == ""

    def test_start_converts_html_inside_background_factory(self, qtbot, tmp_path):
        service = RecordingService()
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.provider_combo.setCurrentText("Mock(测试)")
        page.selected_path = self._html_file(tmp_path)
        page.start_button.click()
        import asyncio

        asyncio.run(bridge.submissions[-1]())
        call = service.calls[0]
        assert "# 缓存指南" in call["text"]
        assert "<h1>" not in call["text"]
        assert call["title_hint"] == "缓存指南"


class TestHtmlNavigation:
    HTML = (
        "<html><body><h1>缓存指南</h1><p>缓存可以降低访问延迟,提升整机性能。</p>"
        "</body></html>"
    )

    def _page(self, qtbot, tmp_path):
        path = tmp_path / "art.html"
        path.write_text(self.HTML, encoding="utf-8")
        service = RecordingService()
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.provider_combo.setCurrentText("Mock(测试)")
        page.selected_path = str(path)
        return page, service, bridge

    def test_navigate_deferred_until_conversion_succeeds(self, qtbot, tmp_path):
        import asyncio

        page, service, bridge = self._page(qtbot, tmp_path)
        emitted = []
        page.navigate.connect(emitted.append)
        page.start_button.click()
        assert emitted == []
        payload = asyncio.run(bridge.submissions[-1]())
        bridge.dones[-1](payload)
        assert emitted == ["tasks"]
        assert service.calls and "# 缓存指南" in service.calls[0]["text"]

    def test_conversion_failure_keeps_user_on_page(self, qtbot, tmp_path, monkeypatch):
        import asyncio

        from tech_article_translator.core.exceptions import ParseError
        import tech_article_translator.parsers.html_parser as html_parser

        monkeypatch.setattr(
            html_parser, "html_to_markdown",
            lambda raw: (_ for _ in ()).throw(ParseError("bad html")),
        )
        page, service, bridge = self._page(qtbot, tmp_path)
        emitted = []
        notified = []
        page.navigate.connect(emitted.append)
        page.notify.connect(notified.append)
        page.start_button.click()
        payload = asyncio.run(bridge.submissions[-1]())
        bridge.dones[-1](payload)
        assert emitted == []
        assert service.calls == []
        assert any("HTML 导入失败" in message for message in notified)


class TestModelCombo:
    def test_model_options_follow_provider(self, qtbot):
        service = RecordingService()
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.provider_combo.setCurrentText("DeepSeek")
        models = [page.model_combo.itemText(i) for i in range(page.model_combo.count())]
        assert "deepseek-chat" in models and "deepseek-reasoner" in models

    def test_selected_model_reaches_polish_service(self, qtbot):
        import asyncio

        service = RecordingService()
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.provider_combo.setCurrentText("Mock(测试)")
        page.model_combo.setCurrentText("mock")
        page.paste_box.setPlainText("# 中文标题\n\n中文段落内容完整。\n")
        page.start_button.click()
        asyncio.run(bridge.submissions[-1]())
        assert service.calls[0]["model_name"] == "mock"


class TestUrlDuplicateHint:
    def _page(self, qtbot, dup_result):
        class DupRecordingService(RecordingService):
            url_ledger = None  # 弹窗已打桩,仅满足参数求值

            async def check_duplicate(self, url):
                self.checked_url = url
                return dup_result

        service = DupRecordingService()
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.url_input.setText("https://example.com/a")
        return page, service, bridge

    def test_known_url_shows_hint(self, qtbot, monkeypatch):
        import asyncio

        import tech_article_translator.ui.pages.polish_page as page_module

        monkeypatch.setattr(page_module, "show_duplicate_dialog", lambda *a: None)
        page, service, bridge = self._page(
            qtbot, {"article_id": "https://example.com/a"}
        )
        page._check_url_duplicate()
        bridge.dones[-1](asyncio.run(bridge.submissions[-1]()))
        assert "已处理过" in page.url_status_label.text()
        assert service.checked_url == "https://example.com/a"

    def test_unknown_url_clears_hint(self, qtbot):
        import asyncio

        page, _, bridge = self._page(qtbot, None)
        page._check_url_duplicate()
        bridge.dones[-1](asyncio.run(bridge.submissions[-1]()))
        assert page.url_status_label.text() == ""


class TestUrlHintEdgeCases:
    def test_stale_callback_for_old_url_is_dropped(self, qtbot, monkeypatch):
        import tech_article_translator.ui.pages.polish_page as page_module

        service = RecordingService()
        service.url_ledger = None
        service.check_duplicate_result = {"article_id": "x"}
        bridge = FakeBridge()
        page = PolishPage(service, bridge)
        qtbot.addWidget(page)
        page.url_input.setText("https://example.com/a")
        popups = []
        monkeypatch.setattr(
            page_module, "show_duplicate_dialog",
            lambda parent, url, ledger: popups.append(url),
        )
        page._render_url_hint({"article_id": "x"}, "https://example.com/a")
        assert popups
        page.url_input.setText("https://example.com/fresh")
        page._render_url_hint({"article_id": "x"}, "https://example.com/a")
        assert page.url_status_label.text() == ""
        assert len(popups) == 1
