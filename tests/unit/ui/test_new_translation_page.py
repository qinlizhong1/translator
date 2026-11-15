import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage  # noqa: E402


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

    def test_collect_converts_html_to_markdown(self, qtbot, tmp_path):
        html = tmp_path / "art.html"
        html.write_text(
            "<html><body><h1>Cache Guide</h1><p>Caches reduce latency here.</p></body></html>",
            encoding="utf-8",
        )
        page, _, _ = make_page(qtbot)
        page.handle_file_paths([str(html)])
        args = page.collect_start_arguments()
        assert "# Cache Guide" in args["text"]
        assert "Caches reduce latency" in args["text"]
        assert "<h1>" not in args["text"]
        assert args["title_hint"] == "Cache Guide"
