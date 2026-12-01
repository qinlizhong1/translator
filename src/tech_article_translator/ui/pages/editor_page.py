"""Side-by-side editor page (spec 15.5): chapter nav, paired editors,
manual edits (history-recorded), single-node retranslation, export."""

import asyncio

from tech_article_translator.ui.pages.new_translation_page import (
    NewTranslationPage,
)


def build_provider_by_name(name: str, db_path=None, model=None):
    return NewTranslationPage._build_provider(name, db_path=db_path, model=model)

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

STATUS_HINTS = {"completed": "已完成", "failed": "失败", "pending": "待翻译"}


class _RowWidget(QWidget):
    def __init__(self, editor_row, page, parent=None):
        super().__init__(parent)
        self.editor_row = editor_row
        self.page = page

        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel(
            f"{editor_row.node_id} · {editor_row.node_type} · "
            f"{STATUS_HINTS.get(editor_row.status, editor_row.status)}"
        )
        if editor_row.manually_edited:
            title.setText(title.text() + " · 已人工编辑")
        self.issues_label = QLabel(editor_row.issues)
        self.issues_label.setStyleSheet("color: #c0392b;" if editor_row.issues else "")
        self.retranslate_button = QPushButton("重新翻译")
        self.retranslate_button.setEnabled(not editor_row.manually_edited)
        if editor_row.manually_edited:
            self.retranslate_button.setToolTip("人工修改的段落不会被自动覆盖")
        header.addWidget(title)
        header.addWidget(self.issues_label, 1)
        header.addWidget(self.retranslate_button)
        layout.addLayout(header)

        pair = QHBoxLayout()
        self.original_edit = QPlainTextEdit()
        self.original_edit.setPlainText(editor_row.original)
        self.original_edit.setReadOnly(True)
        self.original_edit.setMaximumHeight(110)
        self.translated_edit = QPlainTextEdit()
        self.translated_edit.setPlainText(editor_row.translated)
        self.translated_edit.setMaximumHeight(110)
        pair.addWidget(self.original_edit)
        pair.addWidget(self.translated_edit)
        layout.addLayout(pair)

        self.retranslate_button.clicked.connect(self._retranslate)

    def _retranslate(self):
        self.page.request_retranslate(self.editor_row.node_id)


class EditorPage(QWidget):
    navigate = Signal(str)
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self.article_id: str | None = None
        self.row_widgets: dict[str, _RowWidget] = {}

        layout = QHBoxLayout(self)

        self.chapter_list = QListWidget()
        self.chapter_list.setFixedWidth(180)
        self.chapter_list.currentRowChanged.connect(lambda _r: self._apply_filter())
        layout.addWidget(self.chapter_list)

        right = QVBoxLayout()
        actions = QHBoxLayout()
        self.title_label = QLabel("未打开文章")
        self.save_button = QPushButton("保存修改")
        self.quality_button = QPushButton("质量检查")
        self.export_button = QPushButton("导出")
        actions.addWidget(self.title_label, 1)
        actions.addWidget(self.save_button)
        actions.addWidget(self.quality_button)
        actions.addWidget(self.export_button)
        right.addLayout(actions)

        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.rows_container)
        right.addWidget(scroll, 1)
        layout.addLayout(right, 1)

        self.save_button.clicked.connect(self._save_all)
        self.quality_button.clicked.connect(self._run_quality)
        self.export_button.clicked.connect(self._export)

    def open_article(self, article_id: str) -> None:
        self.article_id = article_id
        self.title_label.setText(f"文章:{article_id}")
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.load_editor_rows(article_id),
                self._render,
                self._on_error,
            )
        else:
            self._render(asyncio.run(self.service.load_editor_rows(article_id)))

    def _on_error(self, error) -> None:
        self.notify.emit(f"编辑页加载失败:{error}")

    def _render(self, rows) -> None:
        for widget in self.row_widgets.values():
            self.rows_layout.removeWidget(widget)
            widget.deleteLater()
        self.row_widgets = {}

        chapters: list[tuple[str, str]] = []
        for editor_row in rows:
            key = (editor_row.chapter_id, editor_row.chapter_title)
            if key not in chapters:
                chapters.append(key)
        # 过滤按 chapter_id:多个无标题章节按标题会折叠到一起
        self._chapter_keys = [chapter_id for chapter_id, _ in chapters]
        self.chapter_list.blockSignals(True)
        self.chapter_list.clear()
        self.chapter_list.addItem("全部章节")
        for _, title in chapters:
            self.chapter_list.addItem(title or "(无标题)")
        self.chapter_list.setCurrentRow(0)
        self.chapter_list.blockSignals(False)

        for editor_row in rows:
            widget = _RowWidget(editor_row, self)
            self.rows_layout.insertWidget(self.rows_layout.count() - 1, widget)
            self.row_widgets[editor_row.node_id] = widget
        self._rows_meta = rows
        self._apply_filter()

    def _apply_filter(self) -> None:
        index = self.chapter_list.currentRow()
        if index <= 0:
            for widget in self.row_widgets.values():
                widget.show()
            return
        rows = getattr(self, "_rows_meta", [])
        keys = getattr(self, "_chapter_keys", [])
        visible_chapter = keys[index - 1] if 0 < index <= len(keys) else None
        for editor_row in rows:
            widget = self.row_widgets.get(editor_row.node_id)
            if widget is None:
                continue
            widget.setVisible(
                visible_chapter is None or editor_row.chapter_id == visible_chapter
            )

    def _run_quality(self) -> None:
        if self.article_id is None:
            return
        article_id = self.article_id

        def factory():
            return self.service.run_quality_checks(article_id, with_semantic=False)

        if self.bridge is not None:
            self.bridge.submit(factory, lambda _r: self.open_article(article_id), self._on_error)
        else:
            import asyncio

            asyncio.run(factory())
            self.open_article(article_id)

    def _save_all(self) -> None:
        if self.article_id is None:
            return
        rows = getattr(self, "_rows_meta", [])
        changed = []
        for editor_row in rows:
            widget = self.row_widgets.get(editor_row.node_id)
            if widget is None:
                continue
            current = widget.translated_edit.toPlainText()
            if current != editor_row.translated:
                changed.append((editor_row.node_id, current))
        if not changed:
            self.notify.emit("没有检测到修改")
            return

        article_id = self.article_id

        async def do():
            for node_id, text in changed:
                await self.service.save_manual_edit(article_id, node_id, text)
            return len(changed)

        if self.bridge is not None:
            self.bridge.submit(
                do,
                lambda count: self.notify.emit(f"已保存 {count} 处人工修改"),
                self._on_error,
            )
        else:
            asyncio.run(do())
            self.notify.emit(f"已保存 {len(changed)} 处人工修改")

    def request_retranslate(self, node_id: str) -> None:
        if self.article_id is None:
            return
        article_id = self.article_id

        def factory():
            async def run():
                provider_name = await self.service.provider_hint(article_id)
                model_hint = getattr(self.service, "provider_model_hint", None)
                model = (
                    await model_hint(article_id)
                    if model_hint is not None
                    else None
                )
                provider = build_provider_by_name(
                    provider_name,
                    db_path=getattr(
                        getattr(self.service, "db", None), "db_path", None
                    ),
                    model=model,
                )
                return await self.service.retranslate_node(
                    article_id,
                    node_id,
                    provider=provider,
                    provider_name=provider_name,
                    model_name=getattr(provider.config, "model", provider_name),
                )

            return run()

        on_done = lambda _result: self.open_article(article_id)  # noqa: E731
        if self.bridge is not None:
            self.bridge.submit(factory, on_done, self._on_error)
        else:
            asyncio.run(factory())
            self.open_article(article_id)


    def _export(self) -> None:
        if self.article_id is None:
            return
        out_dir = QFileDialog.getExistingDirectory(self, "选择导出目录")
        if not out_dir:
            return
        article_id = self.article_id

        def factory():
            return self.service.export_article(article_id, out_dir)

        def done(result):
            if result.md_path is not None:
                self.notify.emit(f"已导出:{result.md_path}")
            else:
                self.notify.emit("完整性校验失败,未导出文章文件")

        if self.bridge is not None:
            self.bridge.submit(factory, done, self._on_error)
        else:
            done(asyncio.run(factory()))
