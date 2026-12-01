"""New translation page (spec 15.3). URL import disabled until Phase 5."""

from tech_article_translator.ui.pages.url_ledger_page import (
    show_duplicate_dialog,
)
from PySide6.QtCore import QTimer, Signal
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
    "自动（按文章分析）": "auto",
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


def _model_options(provider_name: str, entries: dict) -> list[str]:
    from tech_article_translator.providers.factory import model_options

    entry = entries.get(provider_name) or {}
    return model_options(provider_name, configured=entry.get("model", ""))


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
        self.url_status_label = QLabel("")
        self.url_status_label.setStyleSheet("color: #c0392b;")
        self.url_status_label.setWordWrap(True)
        source_form.addRow(self.url_status_label)

        self.paste_box = QPlainTextEdit()
        self.paste_box.setPlaceholderText("或直接粘贴 Markdown 文本(有文件时以文件为准)")
        self.paste_box.setMaximumHeight(160)
        source_form.addRow("粘贴", self.paste_box)
        layout.addLayout(source_form)

        options = QFormLayout()
        self.style_combo = QComboBox()
        self.style_combo.addItems(list(STYLE_ITEMS))
        self.style_combo.setCurrentText("专业准确")
        options.addRow("翻译风格", self.style_combo)

        self.provider_combo = QComboBox()
        self.provider_items = dict(PROVIDER_ITEMS)
        self.provider_combo.addItems(list(self.provider_items))
        options.addRow("服务商", self.provider_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setToolTip("同一服务商下的具体型号,可直接输入清单外的型号")
        options.addRow("具体模型", self.model_combo)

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

        self._dup_popup_url = ""
        self._url_check_timer = QTimer(self)
        self._url_check_timer.setSingleShot(True)
        self._url_check_timer.setInterval(400)
        self._url_check_timer.timeout.connect(self._check_url_duplicate)
        self.url_input.textChanged.connect(self._on_url_text_changed)
        self.setAcceptDrops(True)
        self._provider_entries: dict[str, dict] = {}
        self.provider_combo.currentTextChanged.connect(self._repopulate_model_combo)
        self._repopulate_model_combo()
        self.file_button.clicked.connect(self._pick_file)
        self.browse_button.clicked.connect(self._browse_output_dir)
        self.start_button.clicked.connect(self._start)
        self._load_default_output_dir()
        self._load_default_provider()

    def _on_url_text_changed(self, _text: str) -> None:
        """输入一变就清掉旧提示(旧结果对当前输入已无意义),再防抖重查。"""
        self.url_status_label.setText("")
        self._url_check_timer.start()

    def _check_url_duplicate(self) -> None:
        """输入停顿后即时查台账:命中给红字提示(开始时的拦截仍是权威)。"""
        url = self.url_input.text().strip()
        if not url:
            self.url_status_label.setText("")
            self._dup_popup_url = ""
            return
        if self.bridge is None:
            import asyncio

            hit = asyncio.run(self.service.check_duplicate(url))
            self._render_url_hint(hit, url)
            return

        def factory():
            return self.service.check_duplicate(url)

        def done(hit, _url=url):
            self._render_url_hint(hit, _url)

        self.bridge.submit(factory, done, lambda _e: None)

    def _render_url_hint(self, hit, url: str = "") -> None:
        if url and url != self.url_input.text().strip():
            return  # 乱序竞态:回调晚到时输入已变,过期结果直接丢弃
        if hit:
            self.url_status_label.setText(
                "此 URL 已处理过;如需重跑,请先在 URL 记录文件中删除对应行"
                "(侧边栏 URL 记录 可打开)"
            )
            if url != self._dup_popup_url:
                self._dup_popup_url = url
                show_duplicate_dialog(self, url, self.service.url_ledger)
        else:
            self.url_status_label.setText("")
            self._dup_popup_url = ""

    def _repopulate_model_combo(self) -> None:
        name = self.provider_items.get(self.provider_combo.currentText(), "mock")
        models = _model_options(name, self._provider_entries)
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        self.model_combo.blockSignals(False)

    def _load_default_provider(self) -> None:
        if self.bridge is None:
            return

        def factory():
            async def _load():
                name = await self.service.get_setting("default_provider", None)
                providers = await self.service.get_setting("providers", [])
                return name, providers

            return _load()

        def done(payload):
            name, providers = payload
            # 自定义模型(模型配置页保存的名字)加入下拉框
            self._provider_entries = {
                entry.get("name", ""): entry for entry in providers or []
            }
            for entry in providers or []:
                entry_name = entry.get("name", "")
                if entry_name and entry_name not in self.provider_items.values():
                    self.provider_items[entry_name] = entry_name
                    self.provider_combo.addItem(entry_name)
            if not name:
                return
            for label, value in self.provider_items.items():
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
            async def _load():
                style = await self.service.get_setting("style", None)
                tokens = await self.service.get_setting("target_tokens", None)
                export_dir = await self.service.get_setting("export_dir", default)
                return style, tokens, export_dir
            return _load()

        def done(payload):
            style, tokens, export_dir = payload
            # 设置页保存的默认风格/分段预算作为表单初始值(用户可再改)
            if style:
                for label, code in STYLE_ITEMS.items():
                    if code == style:
                        self.style_combo.setCurrentText(label)
                        break
            if tokens:
                self.target_tokens.setValue(int(tokens))
            self.output_dir_edit.setText(export_dir or default)

        self.bridge.submit(factory, done, lambda _e: None)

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
                "provider_name": self.provider_items.get(
                    self.provider_combo.currentText(), "mock"
                ),
                "style": STYLE_ITEMS[self.style_combo.currentText()],
                "target_tokens": self.target_tokens.value(),
                "image_mode": IMAGE_MODES[self.image_combo.currentText()],
                "model": self.model_combo.currentText().strip(),
            }
        if self.selected_path:
            from pathlib import Path

            text = Path(self.selected_path).read_text(encoding="utf-8")
            source_path = self.selected_path
        else:
            text = self.paste_box.toPlainText()
            source_path = None
        # HTML→Markdown 可能触发数十次同步 HEAD 请求(恢复图片 CDN URL),
        # 决不能在 UI 线程的 collect 阶段做:标记后留给后台 factory 转换
        is_html = bool(source_path) and source_path.lower().endswith((".html", ".htm"))
        first_line = (
            ""
            if is_html
            else next(
                (line.lstrip("# ").strip() for line in text.splitlines() if line.strip()),
                "未命名文章",
            )
        )
        return {
            "text": text,
            "title_hint": first_line,
            "source_path": source_path,
            "html": is_html,
            "provider_name": self.provider_items.get(
                    self.provider_combo.currentText(), "mock"
                ),
            "style": STYLE_ITEMS[self.style_combo.currentText()],
            "target_tokens": self.target_tokens.value(),
            "image_mode": IMAGE_MODES[self.image_combo.currentText()],
            "model": self.model_combo.currentText().strip(),
        }

    def _start(self):
        args = self.collect_start_arguments()
        if not args.get("url") and not args["text"].strip():
            self.notify.emit("请先填写 URL、选择文件或粘贴文本")
            return
        output_dir = self.output_dir_edit.text().strip()
        import asyncio

        model_choice = (args.get("model") or "").strip() or None
        provider = self._build_provider(
            args["provider_name"],
            db_path=getattr(getattr(self.service, "db", None), "db_path", None),
            model=model_choice,
        )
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
                source_url = url or None

                if args.get("html"):
                    from tech_article_translator.core.exceptions import TranslationAppError
                    from tech_article_translator.parsers.html_parser import html_to_markdown

                    try:
                        text = await asyncio.to_thread(html_to_markdown, text)
                    except TranslationAppError as error:
                        self.notify.emit(f"HTML 导入失败:{error}")
                        return None
                    title = title or next(
                        (
                            line.lstrip("# ").strip()
                            for line in text.splitlines()
                            if line.strip()
                        ),
                        "未命名文章",
                    )

                # HTML 文件:提取原始 URL 用于查重
                if not source_url and args["source_path"] and args["source_path"].lower().endswith((".html", ".htm")):
                    from tech_article_translator.parsers.html_parser import extract_html_metadata
                    from pathlib import Path as P

                    try:
                        meta = extract_html_metadata(P(args["source_path"]).read_text(encoding="utf-8"))
                        source_url = meta.get("url") or None
                        if meta.get("title") and not title:
                            title = meta["title"]
                    except Exception:
                        pass

                # 查重:同 URL + 同类型 + completed → 不重复处理
                if source_url:
                    dup = await self.service.check_duplicate(source_url)
                    if dup:
                        return None, dup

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
                    model_name=(
                        model_choice
                        or getattr(provider.config, "model", args["provider_name"])
                    ),
                    style=args["style"],
                    target_tokens=args["target_tokens"],
                    source_url=source_url,
                    cancel_event=asyncio.Event(),
                )
                article_id = f"a-{compute_content_hash(text)[:12]}"
                return result, article_id

            return run()

        def on_done(payload):
            if payload is None:
                return
            # HTML 输入:转换可能失败,跳页推迟到任务真正启动之后
            if args.get("html"):
                self.navigate.emit("tasks")
            _result, article_id = payload
            if isinstance(article_id, dict):
                self.notify.emit(
                    f"这篇文章已经处理过(URL: {article_id.get('article_id', '')});"
                    "如需重翻,请删除 URL 记录文件中该行后重试(侧边栏 URL 记录 可打开)"
                )
                return
            if not output_dir:
                return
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
        if not args.get("html"):
            self.navigate.emit("tasks")

    @staticmethod
    def _build_provider(provider_name: str, db_path=None, model=None):
        """db_path:合并模型配置页保存的 base_url/model;model:任务页下拉
        选中的具体型号,优先于页面保存的默认型号。"""
        from tech_article_translator.providers.factory import (
            build_provider,
            build_provider_from_settings,
        )

        if provider_name == "mock":
            from tech_article_translator.providers.mock_provider import MockProvider

            return MockProvider()
        if db_path is not None:
            return build_provider_from_settings(provider_name, db_path, model=model)
        return build_provider(provider_name, model=model)

    def _on_error(self, error):
        self.notify.emit(f"翻译启动失败:{error}")
