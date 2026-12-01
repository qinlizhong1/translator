import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from tech_article_translator.ui.pages.new_translation_page import (  # noqa: E402
    NewTranslationPage,
    STYLE_ITEMS,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeBridge:
    def __init__(self):
        self.submissions = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append(factory)


class FakeService:
    def __init__(self):
        self.calls = []

    async def set_setting(self, key, value):
        pass

    async def get_setting(self, key, default=None):
        return default

    async def start_translation(self, **kwargs):
        self.calls.append(kwargs)
        return "result"


def make_page(qtbot, tmp_path=None):
    service = FakeService()
    bridge = FakeBridge()
    page = NewTranslationPage(service, bridge)
    qtbot.addWidget(page)
    return page, service, bridge


@pytest.fixture
def md_file(tmp_path):
    path = tmp_path / "a.md"
    path.write_text("# File Article\n\nBody from file.\n", encoding="utf-8")
    return str(path)


def test_url_field_enabled_with_hint(qtbot):
    page, _, _ = make_page(qtbot)
    assert page.url_input.isEnabled()
    assert "http" in page.url_input.placeholderText()


def test_file_paths_update_state(qtbot):
    page, _, _ = make_page(qtbot)
    page.handle_file_paths(["/tmp/article.md"])
    assert page.selected_path == "/tmp/article.md"
    assert "/tmp/article.md" in page.file_label.text()


def test_collect_arguments_prefers_file_over_paste(qtbot, md_file):
    page, _, _ = make_page(qtbot)
    page.handle_file_paths([md_file])
    page.paste_box.setPlainText("# Pasted\n\ncontent")
    args = page.collect_start_arguments()
    assert args["source_path"] == md_file
    assert args["text"].startswith("# File Article")  # file wins


def test_collect_arguments_uses_paste_when_no_file(qtbot):
    page, _, _ = make_page(qtbot)
    page.paste_box.setPlainText("# Only paste\n")
    args = page.collect_start_arguments()
    assert args["source_path"] is None
    assert args["text"].startswith("# Only paste")


def test_start_submits_and_navigates(qtbot, md_file):
    page, service, bridge = make_page(qtbot)
    page.handle_file_paths([md_file])
    with qtbot.waitSignal(page.navigate, timeout=1000) as blocker:
        page.start_button.click()
    assert blocker.args == ["tasks"]
    import asyncio

    # 最后一次提交是翻译工厂(首次提交是构造时的默认输出目录加载)
    asyncio.run(bridge.submissions[-1]())
    assert service.calls and service.calls[0]["provider_name"] == "mock"


def test_style_choices_available(qtbot):
    page, _, _ = make_page(qtbot)
    styles = [page.style_combo.itemText(i) for i in range(page.style_combo.count())]
    assert any("专业" in s for s in styles)


class TestHtmlFileSupport:
    def test_drop_accepts_html(self, qtbot):
        page, _, _ = make_page(qtbot)
        page.handle_file_paths(["/tmp/a.html"])
        assert page.selected_path == "/tmp/a.html"

    def test_collect_html_returns_raw_for_background_conversion(self, qtbot, tmp_path):
        """HTML→Markdown 可能触发数十次 HEAD 请求(恢复图片 CDN URL),
        collect 在 UI 线程执行,不得在这里做转换。"""
        html = tmp_path / "art.html"
        html.write_text(
            "<html><body><h1>Cache Guide</h1><p>Caches reduce latency here.</p></body></html>",
            encoding="utf-8",
        )
        page, _, _ = make_page(qtbot)
        page.handle_file_paths([str(html)])
        args = page.collect_start_arguments()
        assert args["html"] is True
        assert "<h1>Cache Guide</h1>" in args["text"]
        assert args["title_hint"] == ""

    def test_start_converts_html_inside_background_factory(self, qtbot, tmp_path):
        html = tmp_path / "art.html"
        html.write_text(
            "<html><body><h1>Cache Guide</h1><p>Caches reduce latency here.</p></body></html>",
            encoding="utf-8",
        )
        page, service, bridge = make_page(qtbot)
        page.handle_file_paths([str(html)])
        page.start_button.click()
        import asyncio

        asyncio.run(bridge.submissions[-1]())
        call = service.calls[0]
        assert "# Cache Guide" in call["text"]
        assert "Caches reduce latency" in call["text"]
        assert "<h1>" not in call["text"]
        assert call["title_hint"] == "Cache Guide"


class CallbackBridge(FakeBridge):
    """Also records on_done callbacks so tests can drive them."""

    def __init__(self):
        super().__init__()
        self.dones = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append(factory)
        self.dones.append(on_done)


class TestHtmlStartNavigation:
    HTML = (
        "<html><body><h1>Cache Guide</h1><p>Caches reduce latency here.</p>"
        "</body></html>"
    )

    def _page(self, qtbot, tmp_path):
        html = tmp_path / "art.html"
        html.write_text(self.HTML, encoding="utf-8")
        service = FakeService()
        bridge = CallbackBridge()
        page = NewTranslationPage(service, bridge)
        qtbot.addWidget(page)
        page.handle_file_paths([str(html)])
        return page, service, bridge

    def test_navigate_deferred_until_conversion_succeeds(self, qtbot, tmp_path):
        import asyncio

        page, service, bridge = self._page(qtbot, tmp_path)
        emitted = []
        page.navigate.connect(emitted.append)
        page.start_button.click()
        assert emitted == []  # HTML 转换尚未完成,不能先跳页
        payload = asyncio.run(bridge.submissions[-1]())
        bridge.dones[-1](payload)
        assert emitted == ["tasks"]
        assert service.calls and "# Cache Guide" in service.calls[0]["text"]

    def test_conversion_failure_keeps_user_on_page(self, qtbot, tmp_path, monkeypatch):
        import asyncio

        from tech_article_translator.core.exceptions import ParseError
        import tech_article_translator.parsers.html_parser as html_parser

        def broken(raw):
            raise ParseError("bad html")

        monkeypatch.setattr(html_parser, "html_to_markdown", broken)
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


class TestSettingsDefaults:
    def test_style_and_target_tokens_settings_seed_the_form(self, qtbot):
        """设置页保存的默认风格/每段目标 Token 必须被本页消费为初始值。"""

        class SettingsService(FakeService):
            def __init__(self):
                super().__init__()
                self.values = {
                    "style": "natural",
                    "target_tokens": 1200,
                    "export_dir": "",
                }

            async def get_setting(self, key, default=None):
                return self.values.get(key, default)

        service = SettingsService()
        bridge = CallbackBridge()
        page = NewTranslationPage(service, bridge)
        qtbot.addWidget(page)
        import asyncio

        payload = asyncio.run(bridge.submissions[0]())
        bridge.dones[0](payload)
        assert page.style_combo.currentText() == "自然中文"
        assert page.target_tokens.value() == 1200


def test_style_defaults_to_professional(qtbot):
    """翻译风格默认"专业准确":自动(按文章分析)只是可选项,
    不应作为未加说明的默认值。"""
    page, _, _ = make_page(qtbot)
    assert page.style_combo.currentText() == "专业准确"
    assert STYLE_ITEMS[page.style_combo.currentText()] == "professional"


class TestModelCombo:
    def _page(self, qtbot, tmp_path=None):
        service = FakeService()
        bridge = CallbackBridge()
        page = NewTranslationPage(service, bridge)
        qtbot.addWidget(page)
        return page, service, bridge

    def test_model_options_follow_provider(self, qtbot):
        page, _, _ = self._page(qtbot)
        page.provider_combo.setCurrentText("DeepSeek")
        models = [page.model_combo.itemText(i) for i in range(page.model_combo.count())]
        assert "deepseek-chat" in models and "deepseek-v4-pro" in models

    def test_selected_model_reaches_service_and_provider(self, qtbot, monkeypatch):
        from tech_article_translator.ui.pages.new_translation_page import (
            NewTranslationPage,
        )

        captured = {}
        original = NewTranslationPage._build_provider

        def spy(name, db_path=None, model=None):
            captured["name"] = name
            captured["model"] = model
            return original(name, db_path=db_path)

        monkeypatch.setattr(NewTranslationPage, "_build_provider", staticmethod(spy))
        page, service, bridge = self._page(qtbot)
        page.provider_combo.setCurrentText("DeepSeek")
        page.model_combo.setCurrentText("deepseek-v4-pro")
        page.paste_box.setPlainText("# T\n\nBody here.\n")
        page.start_button.click()
        import asyncio

        asyncio.run(bridge.submissions[-1]())
        assert captured["model"] == "deepseek-v4-pro"
        assert service.calls[0]["model_name"] == "deepseek-v4-pro"
