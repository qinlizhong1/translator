"""Tasks page (spec 15.4): progress, chunk detail, pause/resume/cancel."""

import asyncio

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_article_translator.ui.pages.home_page import STATUS_LABELS

POLISH_STATUS_LABELS = {
    "created": "已创建",
    "analyzing": "分析中",
    "ready": "就绪",
    "translating": "润色中",
    "paused": "已暂停",
    "checking": "检查中",
    "completed": "润色完成",
    "failed": "失败",
    "cancelled": "已暂停",
}


class TasksPage(QWidget):
    navigate = Signal(str)
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self.selected_task = None

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addWidget(QLabel("翻译任务"))
        self.refresh_button = QPushButton("刷新")
        header.addStretch(1)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        self.task_table = QTableWidget(0, 4)
        self.task_table.setHorizontalHeaderLabels(["任务", "文章标题", "状态", "进度"])
        self.task_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.task_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.task_table.setSelectionBehavior(QTableWidget.SelectRows)
        from PySide6.QtWidgets import QAbstractItemView
        self.task_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.task_table.cellClicked.connect(self._on_task_selected)
        layout.addWidget(self.task_table)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.chunk_table = QTableWidget(0, 3)
        self.chunk_table.setHorizontalHeaderLabels(["分段", "状态", "错误"])
        self.chunk_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.chunk_table)

        actions = QHBoxLayout()
        self.pause_button = QPushButton("暂停")
        self.resume_button = QPushButton("恢复")
        self.cancel_button = QPushButton("取消")
        self.delete_button = QPushButton("删除选中")
        self.delete_all_button = QPushButton("清除已完成")
        actions.addWidget(self.pause_button)
        actions.addWidget(self.resume_button)
        actions.addStretch(1)
        actions.addWidget(self.delete_button)
        actions.addWidget(self.delete_all_button)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)

        self.refresh_button.clicked.connect(self.refresh_async)
        self.pause_button.clicked.connect(self._pause)
        self.resume_button.clicked.connect(self._resume)
        self.cancel_button.clicked.connect(self._cancel)
        self.delete_button.clicked.connect(self._delete_task)
        self.delete_all_button.clicked.connect(self._delete_completed)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh_async)

    def showEvent(self, event):  # noqa: N802 — Qt naming
        self._timer.start()
        self.refresh_async()
        super().showEvent(event)

    def hideEvent(self, event):  # noqa: N802 — Qt naming
        self._timer.stop()
        super().hideEvent(event)

    def refresh_async(self) -> None:
        loader = getattr(self.service, "list_tasks_with_titles", None) or self.service.list_tasks
        if self.bridge is not None:
            self.bridge.submit(loader, self._render, self._on_error)

    def refresh(self) -> None:
        loader = getattr(self.service, "list_tasks_with_titles", None) or self.service.list_tasks
        self._render(asyncio.run(loader()))

    def _on_error(self, error) -> None:
        self.notify.emit(f"任务加载失败:{error}")

    def _render(self, tasks) -> None:
        selected_id = self.selected_task.id if self.selected_task is not None else None
        scroll_pos = self.task_table.verticalScrollBar().value()
        # 保存多选状态(周期刷新不丢选中)
        prev_selected_ids = set()
        for index in self.task_table.selectedIndexes():
            item = self.task_table.item(index.row(), 0)
            if item:
                prev_selected_ids.add(item.text())

        self.task_table.setRowCount(0)
        row_id_map = {}
        for item in tasks:
            task, title = (item if isinstance(item, tuple) else (item, item.article_id))
            row = self.task_table.rowCount()
            self.task_table.insertRow(row)
            self.task_table.setItem(row, 0, QTableWidgetItem(task.id))
            row_id_map[task.id] = row
            is_polish = getattr(task, "task_type", "translation") == "polishing"
            prefix = "[润色] " if is_polish else ""
            self.task_table.setItem(row, 1, QTableWidgetItem(prefix + title))
            labels = POLISH_STATUS_LABELS if is_polish else STATUS_LABELS
            self.task_table.setItem(
                row, 2,
                QTableWidgetItem(labels.get(task.status.value, task.status.value)),
            )
            self.task_table.setItem(row, 3, QTableWidgetItem(f"{task.progress:.0%}"))

        # 恢复多选(selection model 确保行选中);只在 ≥2 个选中时才走多选路径
        if len(prev_selected_ids) > 1:
            from PySide6.QtCore import QItemSelectionModel

            self.task_table.blockSignals(True)
            model = self.task_table.model()
            sel_model = self.task_table.selectionModel()
            sel_model.clearSelection()
            last_row = 0
            for tid in prev_selected_ids:
                if tid in row_id_map:
                    row = row_id_map[tid]
                    last_row = row
                    for col in range(self.task_table.columnCount()):
                        index = model.index(row, col)
                        sel_model.select(index, QItemSelectionModel.Select)
            # 设 current 但不清选中
            sel_model.setCurrentIndex(
                model.index(last_row, 0), QItemSelectionModel.NoUpdate
            )
            self.task_table.blockSignals(False)
            self.task_table.verticalScrollBar().setValue(scroll_pos)
            return

        if not tasks:
            return
        # 统一解包为 (task, title) 列表,后续代码只操作 task
        unpacked = [
            (item if isinstance(item, tuple) else (item, item.article_id))
            for item in tasks
        ]
        if selected_id is not None:
            for row, (task, _title) in enumerate(unpacked):
                if task.id == selected_id:
                    self.task_table.blockSignals(True)
                    self.task_table.setCurrentCell(row, 0)
                    self.task_table.blockSignals(False)
                    self.task_table.verticalScrollBar().setValue(scroll_pos)
                    return
        self.task_table.setCurrentCell(0, 0)
        self._select_task(unpacked[0][0])
        self.task_table.verticalScrollBar().setValue(scroll_pos)

    def _on_task_selected(self, row: int, _column: int) -> None:
        task_id = self.task_table.item(row, 0).text()
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.get_task(task_id), self._select_task, self._on_error
            )

    def _select_task(self, task) -> None:
        if task is None:
            return
        self.selected_task = task
        self.progress_bar.setValue(int(task.progress * 100))
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.load_chunk_summaries(task.article_id),
                self._render_chunks,
                self._on_error,
            )
        else:
            self._render_chunks(asyncio.run(self.service.load_chunk_summaries(task.article_id)))

    def _render_chunks(self, chunks) -> None:
        self.chunk_table.setRowCount(0)
        for chunk in chunks:
            row = self.chunk_table.rowCount()
            self.chunk_table.insertRow(row)
            self.chunk_table.setItem(row, 0, QTableWidgetItem(chunk.chunk_id))
            status = chunk.translation_status.value
            if chunk.retry_count:
                status += f"(尝试{chunk.retry_count})"
            self.chunk_table.setItem(row, 1, QTableWidgetItem(status))
            self.chunk_table.setItem(row, 2, QTableWidgetItem(chunk.error_message or ""))

    def _pause(self) -> None:
        self.bridge.submit(self.service.cancel_active, lambda _: None, self._on_error)
        self.notify.emit("已请求暂停:完成的分段不会丢失")

    def _resume(self) -> None:
        if self.selected_task is None:
            return
        import asyncio as _asyncio

        from tech_article_translator.ui.pages.new_translation_page import (
            NewTranslationPage,
        )

        article_id = self.selected_task.article_id
        task_record = self.selected_task

        def factory(provider):
            return self.service.resume_translation(
                article_id,
                provider=provider,
                provider_name=task_record.provider,
                model_name=task_record.model,
                cancel_event=_asyncio.Event(),
            )

        def build_then_resume():
            from tech_article_translator.ui.pages.new_translation_page import (
                NewTranslationPage,
            )

            async def run():
                provider = NewTranslationPage._build_provider(task_record.provider)
                return await self.service.resume_translation(
                    article_id,
                    provider=provider,
                    provider_name=task_record.provider,
                    model_name=task_record.model,
                    cancel_event=_asyncio.Event(),
                )

            return run()

        self.bridge.submit(build_then_resume, lambda _r: self.refresh_async(), self._on_error)
        self.notify.emit("恢复任务:已完成分段将跳过")

    def _delete_task(self) -> None:
        rows = sorted(set(index.row() for index in self.task_table.selectedIndexes()), reverse=True)
        if not rows:
            self.notify.emit("请先在列表中选择要删除的任务(可按住 Cmd/Ctrl 多选)")
            return

        task_ids = []
        for row in rows:
            item = self.task_table.item(row, 0)
            if item:
                task_ids.append(item.text())

        from PySide6.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            self, "删除任务",
            f"确认删除选中的 {len(task_ids)} 个任务?\n文章译文和已导出文件不受影响。",
        )
        if answer != QMessageBox.Yes:
            return

        import sqlite3 as _sqlite3

        try:
            conn = _sqlite3.connect(self.service.db.db_path)
            for tid in task_ids:
                conn.execute("DELETE FROM translation_tasks WHERE id = ?", (tid,))
            conn.commit()
            conn.close()
            self.notify.emit(f"已删除 {len(task_ids)} 个任务")
        except Exception as e:
            self.notify.emit(f"删除失败:{e}")
        self.refresh_async()

    def _delete_completed(self) -> None:
        """Delete all completed tasks in one click (direct SQL, no bridge)."""
        task_ids = []
        for row in range(self.task_table.rowCount()):
            status_item = self.task_table.item(row, 2)
            id_item = self.task_table.item(row, 0)
            status_text = status_item.text() if status_item else ""
            if id_item and ("完成" in status_text and "暂停" not in status_text):
                task_ids.append(id_item.text())

        if not task_ids:
            self.notify.emit("没有已完成状态的任务")
            return

        from PySide6.QtWidgets import QMessageBox

        answer = QMessageBox.question(
            self, "清除已完成",
            f"确认删除 {len(task_ids)} 个已完成任务?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        # 直接用 sqlite3 同步删,不走 bridge(避免异步线程问题)
        import sqlite3 as _sqlite3

        try:
            conn = _sqlite3.connect(self.service.db.db_path)
            for tid in task_ids:
                conn.execute("DELETE FROM translation_tasks WHERE id = ?", (tid,))
            conn.commit()
            conn.close()
            self.notify.emit(f"已清除 {len(task_ids)} 个已完成任务")
        except Exception as e:
            self.notify.emit(f"清除失败:{e}")
        self.refresh_async()

    def _cancel(self) -> None:
        task = self.selected_task

        async def do():
            await self.service.cancel_active()
            if task is not None:
                await self.service.cancel_task(task.id)
            return True

        self.bridge.submit(do, lambda _: self.refresh_async(), self._on_error)
