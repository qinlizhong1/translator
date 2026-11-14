"""Home page (spec 15.2): recent tasks with status labels and quick actions."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

STATUS_LABELS = {
    "created": "已创建",
    "analyzing": "分析中",
    "ready": "就绪",
    "translating": "翻译中",
    "paused": "已暂停",
    "checking": "检查中",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已暂停",  # pause semantics carried by cancelled rows (UI shows 已暂停)
}


class HomePage(QWidget):
    navigate = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self._open_editor = None

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("最近翻译"))
        header.addStretch(1)
        self.refresh_button = QPushButton("刷新")
        self.new_button = QPushButton("新建翻译")
        header.addWidget(self.refresh_button)
        header.addWidget(self.new_button)
        layout.addLayout(header)

        self.task_table = QTableWidget(0, 4)
        self.task_table.setHorizontalHeaderLabels(["文章", "状态", "进度", "更新时间"])
        self.task_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.task_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.task_table.setSelectionBehavior(QTableWidget.SelectRows)
        layout.addWidget(self.task_table)

        self.new_button.clicked.connect(lambda: self.navigate.emit("new_translation"))
        self.refresh_button.clicked.connect(self.refresh_async)
        self.task_table.cellDoubleClicked.connect(self._on_double_clicked)

    def refresh_async(self) -> None:
        if self.bridge is not None:
            self.bridge.submit(self.service.list_tasks, self._render, self._on_error)

    def refresh(self) -> None:
        """Synchronous render used by tests with fake services."""
        import asyncio

        self._render(asyncio.run(self.service.list_tasks()))

    def _on_error(self, error) -> None:
        self.setProperty("last_error", str(error))

    def _render(self, tasks) -> None:
        self.task_table.setRowCount(0)
        for task in tasks:
            row = self.task_table.rowCount()
            self.task_table.insertRow(row)
            self.task_table.setItem(row, 0, QTableWidgetItem(task.article_id))
            self.task_table.setItem(
                row, 1,
                QTableWidgetItem(STATUS_LABELS.get(task.status.value, task.status.value)),
            )
            self.task_table.setItem(row, 2, QTableWidgetItem(f"{task.progress:.0%}"))
            self.task_table.setItem(row, 3, QTableWidgetItem((task.updated_at or "")[:19]))

    def _on_double_clicked(self, row: int, _column: int) -> None:
        item = self.task_table.item(row, 0)
        if item is not None and self._open_editor is not None:
            self._open_editor(item.text())
