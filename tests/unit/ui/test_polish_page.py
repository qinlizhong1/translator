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
