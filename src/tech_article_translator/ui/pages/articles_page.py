"""Articles management page: list, open editor, delete."""

import asyncio

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

STATUS_LABELS = {
    "created": "已导入",
    "completed": "已完成",
    "failed": "失败",
    "translating": "翻译中",
    "cancelled": "已暂停",
}


class ArticlesPage(QWidget):
    open_requested = Signal(str)
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self._loaded = []

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("文章管理"))
        header.addStretch(1)
        self.refresh_button = QPushButton("刷新")
        self.delete_button = QPushButton("删除选中")
        header.addWidget(self.refresh_button)
        header.addWidget(self.delete_button)
        layout.addLayout(header)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["标题", "来源", "状态", "更新时间"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table)

        self.refresh_button.clicked.connect(self.refresh)
        self.delete_button.clicked.connect(self._delete_selected)
        self.table.cellDoubleClicked.connect(self._open_row)

    def refresh(self) -> None:
        if self.bridge is not None:
            self.bridge.submit(self.service.list_articles, self._render, self._on_error)
        else:
            self._render(asyncio.run(self.service.list_articles()))

    def showEvent(self, event):  # noqa: N802 — Qt naming
        self.refresh()
        super().showEvent(event)

    def _on_error(self, error) -> None:
        self.notify.emit(f"文章加载失败:{error}")

    def _render(self, articles) -> None:
        self._loaded = list(articles)
        self.table.setRowCount(0)
        for article in articles:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(article.title))
            source = article.source_url or article.source_path or "粘贴"
            self.table.setItem(row, 1, QTableWidgetItem(source))
            self.table.setItem(
                row, 2,
                QTableWidgetItem(STATUS_LABELS.get(article.status, article.status)),
            )
            self.table.setItem(row, 3, QTableWidgetItem(article.updated_at.strftime("%Y-%m-%d %H:%M")))

    def _open_row(self, row: int, _column: int) -> None:
        if 0 <= row < len(self._loaded):
            self.open_requested.emit(self._loaded[row].id)

    def _delete_selected(self) -> None:
        selected = self.table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        if row >= len(self._loaded):
            return
        article = self._loaded[row]
        answer = QMessageBox.question(
            self,
            "删除文章",
            f"确认删除《{article.title}》及其全部翻译数据?此操作不可恢复。",
        )
        if answer != QMessageBox.Yes:
            return
        article_id = article.id
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.delete_article(article_id),
                lambda _: self.refresh(),
                self._on_error,
            )
        else:
            asyncio.run(self.service.delete_article(article_id))
            self.refresh()
