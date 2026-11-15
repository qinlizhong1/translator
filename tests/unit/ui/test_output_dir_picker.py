import asyncio
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    def __init__(self):
        self.settings = {}
        self.exports = []

    async def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    async def set_setting(self, key, value):
        self.settings[key] = value

    async def start_translation(self, **kwargs):
        return "translate-ok"

    async def export_article(self, article_id, out_dir):
        self.exports.append((article_id, str(out_dir)))

        class R:
            md_path = out_dir
            integrity = "ok"

        return R()


class FakeBridge:
    def __init__(self):
        self.submissions = []

    def submit(self, factory, on_done=None, on_error=None):
        self.submissions.append((factory, on_done, on_error))
        result = asyncio.run(factory())
        if on_done:
            on_done(result)


def make_page(qtbot, service=None, bridge=None):
    service = service or FakeService()
    page = NewTranslationPage(service, bridge or FakeBridge())
    qtbot.addWidget(page)
    return page, service


def test_page_has_output_dir_field_with_default(qtbot):
    page, _ = make_page(qtbot)
    assert page.output_dir_edit.text().endswith("data/exports")


def test_browse_updates_output_dir(qtbot, monkeypatch, tmp_path):
    page, _ = make_page(qtbot)
    monkeypatch.setattr(
        "tech_article_translator.ui.pages.new_translation_page.QFileDialog.getExistingDirectory",
        lambda *a, **k: str(tmp_path),
    )
    page.browse_button.click()
    assert page.output_dir_edit.text() == str(tmp_path)


def test_start_persists_export_dir_setting(qtbot):
    page, service = make_page(qtbot)
    page.paste_box.setPlainText("# P\n\nBody.\n")
    page.provider_combo.setCurrentText("Mock(测试)")
    page.output_dir_edit.setText("/tmp/my-output")
    page.start_button.click()
    assert service.settings["export_dir"] == "/tmp/my-output"


def test_start_auto_exports_to_output_dir_after_success(qtbot):
    page, service = make_page(qtbot)
    text = "# Title\n\nSome body text.\n"
    page.paste_box.setPlainText(text)
    page.provider_combo.setCurrentText("Mock(测试)")
    page.output_dir_edit.setText("/tmp/out-choice")
    page.start_button.click()

    from tech_article_translator.models import compute_content_hash

    expected_article = f"a-{compute_content_hash(text)[:12]}"
    assert service.exports == [(expected_article, "/tmp/out-choice")]


def test_provider_combo_defaults_to_configured_provider(qtbot):
    service = FakeService()
    service.settings["default_provider"] = "deepseek"
    page, _ = make_page(qtbot, service=service)
    assert "DeepSeek" in page.provider_combo.currentText()


def test_provider_combo_falls_back_to_mock_without_setting(qtbot):
    page, _ = make_page(qtbot)
    assert "Mock" in page.provider_combo.currentText()
