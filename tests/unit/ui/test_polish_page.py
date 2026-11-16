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
