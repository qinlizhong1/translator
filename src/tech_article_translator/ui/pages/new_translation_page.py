"""New translation page (spec 15.3). URL import disabled until Phase 5."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

STYLE_ITEMS = {
    "专业准确": "professional",
    "自然中文": "natural",
    "忠实原文": "faithful",
    "技术科普": "popular",
}

PROVIDER_ITEMS = {
    "Mock(测试)": "mock",
    "OpenAI": "openai",
    "DeepSeek": "deepseek",
    "智谱 GLM": "glm",
}

IMAGE_MODES = {"保留远程 URL": "keep", "下载到本地": "download"}


class NewTranslationPage(QWidget):
    navigate = Signal(str)
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self.selected_path: str | None = None

        layout = QVBoxLayout(self)

        source_form = QFormLayout()
        file_row = QHBoxLayout()
        self.file_button = QPushButton("选择文件…")
        self.file_label = QLabel("未选择文件(.md / .html,可拖放到本页)")
        file_row.addWidget(self.file_button)
        file_row.addWidget(self.file_label, 1)
        source_form.addRow("文件", file_row)

        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("https://example.com/article(填写后优先于文件/粘贴)")
        source_form.addRow("URL", self.url_input)

        self.paste_box = QPlainTextEdit()
        self.paste_box.setPlaceholderText("或直接粘贴 Markdown 文本(有文件时以文件为准)")
        self.paste_box.setMaximumHeight(160)
        source_form.addRow("粘贴", self.paste_box)
        layout.addLayout(source_form)

        options = QFormLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["英文翻译", "中文润色"])
        self.mode_combo.currentTextChanged.connect(self._on_mode_changed)
        options.addRow("工作模式", self.mode_combo)

        self.style_combo = QComboBox()
        self.style_combo.addItems(list(STYLE_ITEMS))
        options.addRow("翻译风格", self.style_combo)

        self.provider_combo = QComboBox()
        self.provider_combo.addItems(list(PROVIDER_ITEMS))
        options.addRow("模型", self.provider_combo)

        self.polish_level_combo = QComboBox()
        self.polish_level_combo.addItems(["标准润色", "轻度润色", "深度润色"])
        self.polish_level_combo.setEnabled(False)
        options.addRow("润色强度", self.polish_level_combo)

        self.image_combo = QComboBox()
        self.image_combo.addItems(list(IMAGE_MODES))
        source_form.addRow("远程图片", self.image_combo)

        self.target_tokens = QSpinBox()
        self.target_tokens.setRange(500, 60000)
        self.target_tokens.setValue(3800)
        options.addRow("每段目标 Token", self.target_tokens)

        output_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText("译文导出目录(翻译完成后自动导出)")
        self.browse_button = QPushButton("浏览…")
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(self.browse_button)
        options.addRow("输出目录", output_row)
        layout.addLayout(options)

        actions = QHBoxLayout()
        self.start_button = QPushButton("开始翻译")
        actions.addStretch(1)
        actions.addWidget(self.start_button)
        layout.addLayout(actions)
        layout.addStretch(1)

        self.setAcceptDrops(True)
        self.file_button.clicked.connect(self._pick_file)
        self.browse_button.clicked.connect(self._browse_output_dir)
        self.start_button.clicked.connect(self._start)
        self._load_default_output_dir()
        self._load_default_provider()

    def _load_default_provider(self) -> None:
        if self.bridge is None:
            return

        def factory():
            return self.service.get_setting("default_provider", None)

        def done(name):
            if not name:
                return
            for label, value in PROVIDER_ITEMS.items():
                if value == name:
                    self.provider_combo.setCurrentText(label)
                    return

        self.bridge.submit(factory, done, lambda _e: None)

    def _load_default_output_dir(self) -> None:
        default = "data/exports"
        if self.bridge is None:
            self.output_dir_edit.setText(default)
            return

        def factory():
            return self.service.get_setting("export_dir", default)

        def done(value):
            self.output_dir_edit.setText(value or default)

        self.bridge.submit(factory, done, lambda _e: None)

    POLISH_LEVEL_MAP = {"轻度润色": "light", "标准润色": "standard", "深度润色": "deep"}

    def _on_mode_changed(self, text: str) -> None:
        is_polish = "润色" in text
        self.polish_level_combo.setEnabled(is_polish)
        self.start_button.setText("开始润色" if is_polish else "开始翻译")
        self.style_combo.setEnabled(not is_polish)
        self.image_combo.setEnabled(not is_polish)

    def _browse_output_dir(self) -> None:
        current = self.output_dir_edit.text().strip() or ""
        directory = QFileDialog.getExistingDirectory(self, "选择译文输出目录", current)
        if directory:
            self.output_dir_edit.setText(directory)

    def dragEnterEvent(self, event):  # noqa: N802 — Qt naming
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802 — Qt naming
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile().endswith(
                (".md", ".markdown", ".html", ".htm")
            )
        ]
        if paths:
            self.handle_file_paths(paths)

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择文章文件",
            "",
            "文章 (*.md *.markdown *.html *.htm);;Markdown (*.md *.markdown);;"
            "HTML (*.html *.htm);;所有文件 (*)",
        )
        if path:
            self.handle_file_paths([path])

    def handle_file_paths(self, paths: list[str]) -> None:
        self.selected_path = paths[0]
        self.file_label.setText(self.selected_path)

    @property
    def url(self) -> str:
        return self.url_input.text().strip()

    def collect_start_arguments(self) -> dict:
        if self.url:
            return {
                "url": self.url,
                "text": "",
                "title_hint": "",
                "source_path": None,
                "provider_name": PROVIDER_ITEMS[self.provider_combo.currentText()],
                "style": STYLE_ITEMS[self.style_combo.currentText()],
                "target_tokens": self.target_tokens.value(),
                "image_mode": IMAGE_MODES[self.image_combo.currentText()],
            }
        if self.selected_path:
            from pathlib import Path

            raw = Path(self.selected_path).read_text(encoding="utf-8")
            if self.selected_path.lower().endswith((".html", ".htm")):
                from tech_article_translator.core.exceptions import TranslationAppError
                from tech_article_translator.parsers.html_parser import html_to_markdown

                try:
                    raw = html_to_markdown(raw)
                except TranslationAppError as error:
                    self.notify.emit(f"HTML 导入失败:{error}")
                    raise
            text = raw
            source_path = self.selected_path
        else:
            text = self.paste_box.toPlainText()
            source_path = None
        first_line = next(
            (line.lstrip("# ").strip() for line in text.splitlines() if line.strip()),
            "未命名文章",
        )
        return {
            "text": text,
            "title_hint": first_line,
            "source_path": source_path,
            "provider_name": PROVIDER_ITEMS[self.provider_combo.currentText()],
            "style": STYLE_ITEMS[self.style_combo.currentText()],
            "target_tokens": self.target_tokens.value(),
            "image_mode": IMAGE_MODES[self.image_combo.currentText()],
        }

    def _start(self):
        args = self.collect_start_arguments()
        if not args.get("url") and not args["text"].strip():
            self.notify.emit("请先填写 URL、选择文件或粘贴文本")
            return
        output_dir = self.output_dir_edit.text().strip()
        is_polish = "润色" in self.mode_combo.currentText()
        if is_polish:
            self._start_polish(args, output_dir)
            return
        import asyncio

        provider = self._build_provider(args["provider_name"])
        url = args.get("url") or None

        image_mode = args.get("image_mode", "keep")

        def factory():
            async def run():
                await self.service.set_setting("image_mode", image_mode)
                if output_dir:
                    await self.service.set_setting("export_dir", output_dir)
                from tech_article_translator.models import compute_content_hash

                text = args["text"]
                title = args["title_hint"]
                if url:
                    article = await self.service.fetch_url(url)
                    text = article.markdown + "\n"
                    title = article.title
                result = await self.service.start_translation(
                    text=text,
                    title_hint=title,
                    source_path=args["source_path"],
                    provider=provider,
                    provider_name=args["provider_name"],
                    model_name=getattr(provider.config, "model", args["provider_name"]),
                    style=args["style"],
                    target_tokens=args["target_tokens"],
                    cancel_event=asyncio.Event(),
                )
                article_id = f"a-{compute_content_hash(text)[:12]}"
                return result, article_id

            return run()

        def on_done(payload):
            if not output_dir or payload is None:
                return
            _result, article_id = payload
            export = getattr(self.service, "export_article", None)
            if export is None:
                return

            def export_factory():
                return export(article_id, output_dir)

            def done(export_result):
                if getattr(export_result, "md_path", None) is not None:
                    self.notify.emit(f"译文已自动导出:{export_result.md_path}")

            self.bridge.submit(export_factory, done, lambda _e: None)

        self.bridge.submit(factory, on_done, self._on_error)
        self.navigate.emit("tasks")

    def _start_polish(self, args: dict, output_dir: str) -> None:
        import asyncio

        provider = self._build_provider(args["provider_name"])
        level = self.POLISH_LEVEL_MAP.get(
            self.polish_level_combo.currentText(), "standard"
        )
        url = args.get("url") or None

        def factory():
            async def run():
                if url:
                    article = await self.service.fetch_url(url)
                    text = article.markdown + "\n"
                    title = article.title
                else:
                    text = args["text"]
                    title = args["title_hint"]
                from tech_article_translator.models import compute_content_hash

                await self.service.start_polishing(
                    text=text,
                    title_hint=title,
                    source_path=args["source_path"],
                    provider=provider,
                    provider_name=args["provider_name"],
                    model_name=getattr(provider.config, "model", args["provider_name"]),
                    level=level,
                )
                article_id = f"p-{compute_content_hash(text)[:12]}"
                return article_id

            return run()

        def on_done(article_id):
            self.notify.emit("润色完成")
            if output_dir and article_id:
                export = getattr(self.service, "export_article", None)
                if export:

                    def export_factory():
                        from tech_article_translator.export import MarkdownExporter as ME
                        from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository

                        async def _do():
                            repo = DocumentNodeRepository(self.service.db)
                            doc = await repo.load_document(article_id)
                            exporter = ME()
                            from tech_article_translator.export.markdown_exporter import translated_title
                            title = translated_title(doc) or article_id
                            return exporter.export(doc, __import__("pathlib").Path(output_dir), filename=title, relaxed=True)

                        return _do()

                    def done(result):
                        if getattr(result, "md_path", None) is not None:
                            self.notify.emit(f"润色结果已导出:{result.md_path}")

                    self.bridge.submit(export_factory, done, lambda _e: None)

        self.bridge.submit(factory, on_done, self._on_error)
        self.navigate.emit("tasks")

    @staticmethod
    def _build_provider(provider_name: str):
        from tech_article_translator.providers.factory import build_provider
        from tech_article_translator.providers.mock_provider import MockProvider

        if provider_name == "mock":
            return MockProvider()
        return build_provider(provider_name)

    def _on_error(self, error):
        self.notify.emit(f"翻译启动失败:{error}")
