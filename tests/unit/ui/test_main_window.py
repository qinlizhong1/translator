import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.main_window import NAV_ITEMS, MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _OK:
    returncode = 0


def test_main_window_has_seven_nav_items(qapp, tmp_path):
    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    db = Database(tmp_path / "mw.sqlite3")
    bridge = AsyncBridge()
    window = MainWindow(AppService(db), bridge)
    try:
        assert window.sidebar.count() == len(NAV_ITEMS) == 9
        labels = [
            window.sidebar.item(i).text()
            for i in range(window.sidebar.count())
        ]
        assert "首页" in labels and "模型配置" in labels and "系统设置" in labels
    finally:
        bridge.shutdown()
        window.deleteLater()


def test_switch_to_changes_stacked_page(qapp, tmp_path):
    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    db = Database(tmp_path / "mw2.sqlite3")
    bridge = AsyncBridge()
    window = MainWindow(AppService(db), bridge)
    try:
        window.switch_to("new_translation")
        assert window.stack.currentIndex() == window.page_index("new_translation")
        window.switch_to("settings")
        assert window.stack.currentIndex() == window.page_index("settings")
    finally:
        bridge.shutdown()
        window.deleteLater()


def test_each_page_builds_and_has_title(qapp, tmp_path):
    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    db = Database(tmp_path / "mw3.sqlite3")
    bridge = AsyncBridge()
    window = MainWindow(AppService(db), bridge)
    try:
        for key, title in NAV_ITEMS.items():
            window.switch_to(key)
            widget = window.stack.currentWidget()
            assert widget is not None, key
            assert widget.property("page_title") == title
    finally:
        bridge.shutdown()
        window.deleteLater()


def test_page_notify_shows_in_status_bar(qapp, tmp_path):
    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    db = Database(tmp_path / "notify.sqlite3")
    bridge = AsyncBridge()
    window = MainWindow(AppService(db), bridge)
    try:
        window.switch_to("terminology")
        page = window.stack.widget(window.page_index("terminology"))
        page.notify.emit("导入 3 条")
        assert "导入 3 条" in window.statusBar().currentMessage()
    finally:
        bridge.shutdown()
        window.deleteLater()


def test_url_ledger_tab_click_opens_file(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices

    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    import tech_article_translator.ui.pages.url_ledger_page as page_module

    opened = []
    monkeypatch.setattr(
        page_module.subprocess, "run",
        lambda cmd, **kw: opened.append(cmd) or _OK(),
    )
    db = Database(tmp_path / "mw3.sqlite3")
    bridge = AsyncBridge()
    window = MainWindow(AppService(db), bridge)
    try:
        row = list(NAV_ITEMS).index("url_ledger")
        # 第一次点击切换并打开
        window.sidebar.setCurrentRow(row)
        window._on_sidebar_clicked(window.sidebar.item(row))
        # 再次点击已选中项:itemClicked 仍触发(必须重开)
        window._on_sidebar_clicked(window.sidebar.item(row))
        assert len(opened) == 2
        assert "CotEditor" in opened[0]
    finally:
        bridge.shutdown()
        window.deleteLater()
