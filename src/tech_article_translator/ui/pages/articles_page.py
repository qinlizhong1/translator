"""Articles management page: list, open editor, delete."""

import asyncio
from pathlib import Path

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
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

    OUTPUT_DIR_COLUMN = 4

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self._loaded = []
        self._dirs: dict[str, str] = {}

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("文章管理"))
        header.addStretch(1)
        self.refresh_button = QPushButton("刷新")
        self.delete_button = QPushButton("删除选中")
        header.addWidget(self.refresh_button)
        header.addWidget(self.delete_button)
        layout.addLayout(header)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["标题", "来源", "状态", "更新时间", "输出目录"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.table)

        self.refresh_button.clicked.connect(self.refresh)
        self.delete_button.clicked.connect(self._delete_selected)
        self.table.cellDoubleClicked.connect(self._open_row)
        self.table.cellClicked.connect(self._on_cell_clicked)

    def refresh(self) -> None:
        loader = getattr(self.service, "list_articles_with_dirs", None)
        if loader is None:
            async def loader():
                return [(a, None) for a in await self.service.list_articles()]
        if self.bridge is not None:
            self.bridge.submit(loader, self._render, self._on_error)
        else:
            self._render(asyncio.run(loader()))

    def showEvent(self, event):  # noqa: N802 — Qt naming
        self.refresh()
        super().showEvent(event)

    def _on_error(self, error) -> None:
        self.notify.emit(f"文章加载失败:{error}")

    def _render(self, payload) -> None:
        articles = [item[0] for item in payload]
        self._loaded = list(articles)
        self._dirs = {
            item[0].id: item[1] for item in payload if len(item) > 1 and item[1]
        }
        self._titles = {
            item[0].id: (item[2] if len(item) > 2 else item[0].title)
            for item in payload
        }
        self.table.setRowCount(0)
        for item in payload:
            article = item[0]
            output_dir = item[1] if len(item) > 1 else None
            display_title = item[2] if len(item) > 2 else article.title
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(display_title))
            source = article.source_url or article.source_path or "粘贴"
            self.table.setItem(row, 1, QTableWidgetItem(source))
            self.table.setItem(
                row, 2,
                QTableWidgetItem(STATUS_LABELS.get(article.status, article.status)),
            )
            self.table.setItem(row, 3, QTableWidgetItem(article.updated_at.strftime("%Y-%m-%d %H:%M")))
            self.table.setItem(row, 4, QTableWidgetItem(output_dir or "—"))

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column != self.OUTPUT_DIR_COLUMN:
            return
        if not (0 <= row < len(self._loaded)):
            return
        article = self._loaded[row]
        output_dir = self._dirs.get(article.id)
        if not output_dir:
            self.notify.emit("该文章还没有导出记录(先在编辑页导出一次)")
            return
        path = Path(output_dir).expanduser().resolve()
        if not path.is_dir():
            self.notify.emit(f"目录不存在:{output_dir}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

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
