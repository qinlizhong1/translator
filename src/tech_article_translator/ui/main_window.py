"""Main window: left navigation + stacked work area (spec 15.1)."""

from PySide6.QtWidgets import (
    QListWidget,
    QMainWindow,
    QStackedWidget,
    QWidget,
)

NAV_ITEMS = {
    "home": "首页",
    "new_translation": "新建翻译",
    "polish": "新建润色",
    "tasks": "翻译任务",
    "articles": "文章管理",
    "terminology": "术语管理",
    "providers": "模型配置",
    "settings": "系统设置",
    "url_ledger": "URL 记录",
}


def _build_page(key: str, service, bridge) -> QWidget:
    from tech_article_translator.ui.pages.articles_page import ArticlesPage
    from tech_article_translator.ui.pages.home_page import HomePage
    from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage
    from tech_article_translator.ui.pages.providers_page import ProvidersPage
    from tech_article_translator.ui.pages.settings_page import SettingsPage
    from tech_article_translator.ui.pages.tasks_page import TasksPage
    from tech_article_translator.ui.pages.terminology_page import TerminologyPage
    from tech_article_translator.ui.pages.url_ledger_page import UrlLedgerPage

    from tech_article_translator.ui.pages.polish_page import PolishPage

    builders = {
        "home": HomePage,
        "new_translation": NewTranslationPage,
        "polish": PolishPage,
        "tasks": TasksPage,
        "articles": ArticlesPage,
        "terminology": TerminologyPage,
        "providers": ProvidersPage,
        "settings": SettingsPage,
        "url_ledger": UrlLedgerPage,
    }
    return builders[key](service, bridge)


class MainWindow(QMainWindow):
    def __init__(self, service, bridge):
        super().__init__()
        self.service = service
        self.bridge = bridge
        self.setWindowTitle("TechArticleTranslator")
        self.resize(1280, 800)

        self.sidebar = QListWidget()
        self.sidebar.setFixedWidth(180)
        self.sidebar.setSpacing(6)
        self.sidebar.setStyleSheet(
            'QListWidget::item { padding: 8px 12px; }'
        )
        for title in NAV_ITEMS.values():
            self.sidebar.addItem(title)
        self.sidebar.currentRowChanged.connect(self._on_nav_changed)

        self.stack = QStackedWidget()
        self._page_keys: list[str] = []

        from PySide6.QtWidgets import QHBoxLayout

        layout = QHBoxLayout()
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)
        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        for key, title in NAV_ITEMS.items():
            page = _build_page(key, service, bridge)
            self._register_page(key, page, title)
            navigate = getattr(page, "navigate", None)
            if navigate is not None:
                navigate.connect(self.switch_to)
        # currentRowChanged 对"点击已选中项"不触发;URL 记录需要每次点击都打开
        self.sidebar.itemClicked.connect(self._on_sidebar_clicked)

        from tech_article_translator.ui.pages.articles_page import ArticlesPage

        articles_page = self.stack.widget(self.page_index("articles"))
        if isinstance(articles_page, ArticlesPage):
            articles_page.open_requested.connect(self.open_editor)

        from tech_article_translator.ui.pages.editor_page import EditorPage

        self._editor_page = EditorPage(service, bridge)
        self._register_page("editor", self._editor_page, "文章编辑")

        self.statusBar().showMessage("就绪")
        for index in range(self.stack.count()):
            widget = self.stack.widget(index)
            notify = getattr(widget, "notify", None)
            if notify is not None:
                notify.connect(self._show_status)

    def _show_status(self, message: str) -> None:
        text = str(message)
        persistent = any(word in text for word in ("失败", "拒绝", "错误"))
        self.statusBar().showMessage(text, 0 if persistent else 8000)

    def _on_nav_changed(self, row: int) -> None:
        if 0 <= row < len(self._page_keys):
            self.stack.setCurrentIndex(row)

    def _on_sidebar_clicked(self, item) -> None:
        row = self.sidebar.row(item)
        if 0 <= row < len(self._page_keys) and self._page_keys[row] == "url_ledger":
            self.stack.widget(row).open_ledger_file()

    def _register_page(self, key: str, widget: QWidget, title: str) -> None:
        widget.setProperty("page_title", title)
        self.stack.addWidget(widget)
        self._page_keys.append(key)

    def page_index(self, key: str) -> int:
        return self._page_keys.index(key)

    def switch_to(self, key: str) -> None:
        self.stack.setCurrentIndex(self.page_index(key))
        row = list(NAV_ITEMS).index(key) if key in NAV_ITEMS else -1
        if row >= 0:
            self.sidebar.blockSignals(True)
            self.sidebar.setCurrentRow(row)
            self.sidebar.blockSignals(False)

    def open_editor(self, article_id: str) -> None:
        self._editor_page.open_article(article_id)
        self.switch_to("editor")
