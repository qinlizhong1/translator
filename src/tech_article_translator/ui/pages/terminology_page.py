"""Terminology management page (spec 8.1 / nav)."""

import asyncio

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_article_translator.models import TerminologyEntry


class TerminologyPage(QWidget):
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("术语库"))
        header.addStretch(1)
        self.conflict_button = QPushButton("冲突检测")
        self.import_button = QPushButton("导入 CSV")
        self.export_button = QPushButton("导出 CSV")
        self.add_button = QPushButton("新增术语")
        self.delete_button = QPushButton("删除选中")
        header.addWidget(self.conflict_button)
        header.addWidget(self.import_button)
        header.addWidget(self.export_button)
        header.addWidget(self.add_button)
        header.addWidget(self.delete_button)
        layout.addLayout(header)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["英文", "中文", "作用域", "领域", "优先级", "启用"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)

        self.conflict_label = QLabel("")
        layout.addWidget(self.conflict_label)

        self.add_button.clicked.connect(self._add_row)
        self.delete_button.clicked.connect(self._delete_selected)
        self.conflict_button.clicked.connect(self._detect_conflicts)
        self.import_button.clicked.connect(self._import_csv)
        self.export_button.clicked.connect(self._export_csv)
        self._loaded: list[TerminologyEntry] = []

    def refresh(self) -> None:
        if self.bridge is not None:
            self.bridge.submit(
                self.service.list_terminology, self._render, self._on_error
            )
        else:
            self._render(asyncio.run(self.service.list_terminology()))

    def showEvent(self, event):  # noqa: N802 — Qt naming
        self.refresh()
        super().showEvent(event)

    def _on_error(self, error) -> None:
        self.notify.emit(f"术语加载失败:{error}")

    def _render(self, entries) -> None:
        self._loaded = list(entries)
        self.table.setRowCount(0)
        for entry in entries:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._fill_row(row, entry)

    def _fill_row(self, row: int, entry: TerminologyEntry) -> None:
        for column, value in enumerate(
            [entry.source_term, entry.target_term, entry.scope.value,
             entry.domain, str(entry.priority), "是" if entry.enabled else "否"]
        ):
            self.table.setItem(row, column, QTableWidgetItem(value))

    def _add_row(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, value in enumerate(["", "", "global", "", "0", "是"]):
            self.table.setItem(row, column, QTableWidgetItem(value))

    def _save_changed_rows(self) -> None:
        entries = []
        for row in range(self.table.rowCount()):
            source = self.table.item(row, 0).text().strip()
            target = self.table.item(row, 1).text().strip()
            if not source or not target:
                continue
            if row < len(self._loaded):
                loaded = self._loaded[row]
                if loaded.source_term == source and loaded.target_term == target:
                    continue  # unchanged
            entries.append(
                TerminologyEntry(
                    id=f"ui-{source}",
                    source_term=source,
                    target_term=target,
                    enabled=self.table.item(row, 5).text() != "否",
                )
            )
        if not entries:
            self.notify.emit("没有可保存的术语")
            return
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.upsert_terminology(entries),
                lambda _: self.notify.emit(f"已保存 {len(entries)} 条术语"),
                self._on_error,
            )
        else:
            asyncio.run(self.service.upsert_terminology(entries))
            self.notify.emit(f"已保存 {len(entries)} 条术语")

    def _delete_selected(self) -> None:
        selected = self.table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        if row < len(self._loaded):
            entry_id = self._loaded[row].id
            if self.bridge is not None:
                self.bridge.submit(
                    lambda: self.service.delete_terminology(entry_id),
                    lambda _: self.refresh(),
                    self._on_error,
                )
            else:
                asyncio.run(self.service.delete_terminology(entry_id))
                self.refresh()

    def _detect_conflicts(self) -> None:
        if self.bridge is not None:
            self.bridge.submit(
                self.service.detect_conflicts, self._show_conflicts, self._on_error
            )
        else:
            self._show_conflicts(asyncio.run(self.service.detect_conflicts()))

    def _show_conflicts(self, conflicts) -> None:
        if not conflicts:
            self.conflict_label.setText("未检测到术语冲突")
        else:
            self.conflict_label.setText(
                "发现冲突:" + ";".join(f"{a} vs {b}" for a, b in conflicts)
            )

    def _import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入术语 CSV", "", "CSV (*.csv)")
        if not path:
            return
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.import_terminology_csv(path),
                lambda count: (self.notify.emit(f"导入 {count} 条"), self.refresh()),
                self._on_error,
            )
        else:
            count = asyncio.run(self.service.import_terminology_csv(path))
            self.notify.emit(f"导入 {count} 条")
            self.refresh()

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出术语 CSV", "terminology.csv", "CSV (*.csv)")
        if not path:
            return
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.export_terminology_csv(path),
                lambda count: self.notify.emit(f"已导出 {count} 条"),
                self._on_error,
            )
        else:
            count = asyncio.run(self.service.export_terminology_csv(path))
            self.notify.emit(f"已导出 {count} 条")
