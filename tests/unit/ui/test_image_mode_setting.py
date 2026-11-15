import asyncio
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.parsers.webpage_extractor import FetchedArticle  # noqa: E402
from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    def __init__(self):
        self.settings = {}
        self.start_calls = []
        self.downloads = []

    async def set_setting(self, key, value):
        self.settings[key] = value

    async def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    async def start_translation(self, **kwargs):
        self.start_calls.append(kwargs)
        return "ok"

    async def export_article(self, article_id, out_dir):
        class R:
            md_path = out_dir
            integrity = "ok"

        return R()

    async def download_images_for(self, article_id, out_dir):
        self.downloads.append((article_id, out_dir))


class FakeBridge:
    def submit(self, factory, on_done=None, on_error=None):
        result = asyncio.run(factory())
        if on_done:
            on_done(result)


def test_start_persists_image_mode_setting(qtbot):
    service = FakeService()
    page = NewTranslationPage(service, FakeBridge())
    qtbot.addWidget(page)
    page.paste_box.setPlainText("# P\n\nBody.\n")
    page.image_combo.setCurrentText("下载到本地")
    page.provider_combo.setCurrentText("Mock(测试)")
    page.start_button.click()

    assert service.settings.get("image_mode") == "download"
    assert service.start_calls  # 翻译照常发起
