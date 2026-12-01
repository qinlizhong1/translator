"""New polishing page: separate from translation, default deep polish."""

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

PROVIDER_ITEMS = {
    "Mock(测试)": "mock",
    "OpenAI": "openai",
    "DeepSeek": "deepseek",
    "智谱 GLM": "glm",
}

POLISH_LEVEL_MAP = {"轻度润色": "light", "标准润色": "standard", "深度润色": "deep"}

POLISH_MODE_MAP = {"全文深度润色": "fulltext", "逐段润色": "segment"}


class PolishPage(QWidget):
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
        self.url_input.setPlaceholderText("https://(可选,填写后优先于文件)")
        source_form.addRow("URL", self.url_input)
        self.url_status_label = QLabel("")
        self.url_status_label.setStyleSheet("color: #c0392b;")
        self.url_status_label.setWordWrap(True)
        source_form.addRow(self.url_status_label)

        self.paste_box = QPlainTextEdit()
        self.paste_box.setPlaceholderText("或直接粘贴中文机翻文章")
        self.paste_box.setMaximumHeight(160)
        source_form.addRow("粘贴", self.paste_box)
        layout.addLayout(source_form)

        options = QFormLayout()
        self.polish_mode_combo = QComboBox()
        self.polish_mode_combo.addItems(list(POLISH_MODE_MAP))
        self.polish_mode_combo.setCurrentText("全文深度润色")
        self.polish_mode_combo.setToolTip(
            "全文深度润色:整章一次调用自由重写(可合并/拆分段落),"
            "事后校验结构,失败自动回退逐段;逐段润色:每段独立调用,结构逐段锁定"
        )
        options.addRow("润色模式", self.polish_mode_combo)

        self.polish_level_combo = QComboBox()
        self.polish_level_combo.addItems(list(POLISH_LEVEL_MAP))
        self.polish_level_combo.setCurrentText("深度润色")
        options.addRow("润色强度", self.polish_level_combo)

        self.provider_combo = QComboBox()
        self.provider_combo.addItems(list(PROVIDER_ITEMS))
        options.addRow("服务商", self.provider_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setToolTip("同一服务商下的具体型号,可直接输入清单外的型号")
        options.addRow("具体模型", self.model_combo)

        self.context_window = QSpinBox()
        self.context_window.setRange(1, 5)
        self.context_window.setValue(1)
        self.context_window.setToolTip("润色每段时向前/向后各看几段,越大上下文越充分但耗时越长")
        options.addRow("上下文窗口(前/后各几段)", self.context_window)

        output_row = QHBoxLayout()
        self.output_dir_edit = QLineEdit()
        self.output_dir_edit.setPlaceholderText("润色结果导出目录")
        self.browse_button = QPushButton("浏览…")
        output_row.addWidget(self.output_dir_edit, 1)
        output_row.addWidget(self.browse_button)
        options.addRow("输出目录", output_row)
        layout.addLayout(options)

        actions = QHBoxLayout()
        self.start_button = QPushButton("开始润色")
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
        self._load_settings()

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
        from tech_article_translator.providers.factory import model_options

        name = PROVIDER_ITEMS.get(self.provider_combo.currentText(), "")
        if not name:  # 自定义模型名
            name = self.provider_combo.currentText()
        entry = self._provider_entries.get(name) or {}
        models = model_options(name, configured=entry.get("model", ""))
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        self.model_combo.blockSignals(False)

    def _load_settings(self) -> None:
        if self.bridge is None:
            self.output_dir_edit.setText("data/exports/polished")
            self._repopulate_model_combo()
            return

        def factory():
            async def _load():
                provider = await self.service.get_setting("default_provider", None)
                export_dir = await self.service.get_setting("polish_export_dir", "data/exports/polished")
                ctx = await self.service.get_setting("polish_context_window", 1)
                providers = await self.service.get_setting("providers", [])
                return provider, export_dir, ctx, providers
            return _load()

        def done(payload):
            provider, export_dir, ctx, providers = payload
            self._provider_entries = {
                entry.get("name", ""): entry for entry in providers or []
            }
            if provider:
                for label, value in PROVIDER_ITEMS.items():
                    if value == provider:
                        self.provider_combo.setCurrentText(label)
                        break
            self._repopulate_model_combo()
            self.output_dir_edit.setText(export_dir or "data/exports/polished")
            self.context_window.setValue(int(ctx or 1))

        self.bridge.submit(factory, done, lambda _e: None)

    def _browse_output_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "选择润色输出目录", self.output_dir_edit.text())
        if directory:
            self.output_dir_edit.setText(directory)

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        paths = [
            url.toLocalFile() for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile().endswith((".md", ".markdown", ".html", ".htm"))
        ]
        if paths:
            self.selected_path = paths[0]
            self.file_label.setText(self.selected_path)

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择文章文件", "", "文章 (*.md *.markdown *.html *.htm);;所有文件 (*)"
        )
        if path:
            self.selected_path = path
            self.file_label.setText(path)

    def _collect_text(self) -> tuple[str, str, bool]:
        """Returns (text, title_hint, is_html). HTML 不在这里转换:转换可能
        触发数十次同步 HEAD 请求,必须留在后台 factory 执行。"""
        url = self.url_input.text().strip()
        if url:
            return "", "", False  # URL handled in _start
        if self.selected_path:
            from pathlib import Path
            raw = Path(self.selected_path).read_text(encoding="utf-8")
            is_html = self.selected_path.lower().endswith((".html", ".htm"))
            if is_html:
                return raw, "", True
            title = next((l.lstrip("# ").strip() for l in raw.splitlines() if l.strip()), "")
            return raw, title, False
        text = self.paste_box.toPlainText()
        title = next((l.lstrip("# ").strip() for l in text.splitlines() if l.strip()), "")
        return text, title, False

    def _start(self):
        import asyncio
        from tech_article_translator.models import compute_content_hash

        url = self.url_input.text().strip()
        text, title, is_html = self._collect_text()
        if not url and not text.strip():
            self.notify.emit("请先选择文件或粘贴文章")
            return

        provider_name = PROVIDER_ITEMS[self.provider_combo.currentText()]
        model_choice = self.model_combo.currentText().strip() or None
        level = POLISH_LEVEL_MAP.get(self.polish_level_combo.currentText(), "deep")
        mode = POLISH_MODE_MAP.get(self.polish_mode_combo.currentText(), "fulltext")
        output_dir = self.output_dir_edit.text().strip()
        context_window = self.context_window.value()

        from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage
        provider = NewTranslationPage._build_provider(
            provider_name,
            db_path=getattr(getattr(self.service, "db", None), "db_path", None),
            model=model_choice,
        )

        def factory():
            async def run():
                await self.service.set_setting("polish_export_dir", output_dir)
                await self.service.set_setting("polish_context_window", context_window)
                run_text, run_title = text, title
                source_url = url or None

                if is_html:
                    from tech_article_translator.core.exceptions import TranslationAppError
                    from tech_article_translator.parsers.html_parser import html_to_markdown

                    try:
                        run_text = await asyncio.to_thread(html_to_markdown, run_text)
                    except TranslationAppError as error:
                        self.notify.emit(f"HTML 导入失败:{error}")
                        return None
                    run_title = run_title or next(
                        (
                            l.lstrip("# ").strip()
                            for l in run_text.splitlines()
                            if l.strip()
                        ),
                        "",
                    )

                # HTML 文件:提取原始 URL 用于查重
                if not source_url and self.selected_path and self.selected_path.lower().endswith((".html", ".htm")):
                    from tech_article_translator.parsers.html_parser import extract_html_metadata
                    from pathlib import Path as P
                    try:
                        meta = extract_html_metadata(P(self.selected_path).read_text(encoding="utf-8"))
                        source_url = meta.get("url") or None
                        if meta.get("title") and not run_title:
                            run_title = meta["title"]
                    except Exception:
                        pass

                # 查重:同 URL + polishing + completed → 不重复处理
                if source_url:
                    dup = await self.service.check_duplicate(source_url)
                    if dup:
                        return dup

                if url:
                    article = await self.service.fetch_url(url)
                    run_text = article.markdown + "\n"
                    run_title = article.title
                await self.service.start_polishing(
                    text=run_text, title_hint=run_title,
                    source_path=self.selected_path,
                    provider=provider, provider_name=provider_name,
                    model_name=(
                        model_choice
                        or getattr(provider.config, "model", provider_name)
                    ),
                    level=level,
                    context_window=context_window,
                    source_url=source_url,
                    mode=mode,
                    cancel_event=asyncio.Event(),
                )
                return f"p-{compute_content_hash(run_text)[:12]}"
            return run()

        def on_done(article_id):
            # HTML 输入:转换可能失败,跳页推迟到任务真正启动之后
            if is_html and article_id is not None:
                self.navigate.emit("tasks")
            if article_id is None:
                return
            if isinstance(article_id, dict):
                self.notify.emit(
                    f"这篇文章已经处理过(URL: {article_id.get('article_id', '')});"
                    "如需重润色,请删除 URL 记录文件中该行后重试(侧边栏 URL 记录 可打开)"
                )
                return
            self.notify.emit("润色完成")
            if output_dir and article_id:
                from tech_article_translator.export import MarkdownExporter
                from tech_article_translator.export.markdown_exporter import translated_title
                from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
                from pathlib import Path

                async def _export():
                    repo = DocumentNodeRepository(self.service.db)
                    doc = await repo.load_document(article_id)
                    if doc is None:
                        return None

                    from tech_article_translator.resources.image_manager import ImageManager
                    from pathlib import Path as P

                    article_rec = await self.service.articles.get(article_id)
                    source_dir = None
                    if article_rec and article_rec.source_path:
                        source_dir = P(article_rec.source_path).parent
                    elif self.selected_path:
                        source_dir = P(self.selected_path).parent

                    copy_result = None
                    if source_dir and source_dir.is_dir():
                        copy_result = ImageManager().copy_local_images(
                            doc, source_dir, P(output_dir)
                        )

                    title = translated_title(doc) or article_id
                    return MarkdownExporter().export(
                        doc, P(output_dir), filename=title, relaxed=True
                    )
                    return result

                def done(result):
                    if getattr(result, "md_path", None):
                        self.notify.emit(f"润色结果已导出:{result.md_path}")

                self.bridge.submit(_export, done, lambda e: self.notify.emit(f"导出失败:{e}"))

        self.bridge.submit(factory, on_done, self._on_error)
        if not is_html:
            self.navigate.emit("tasks")

    def _on_error(self, error):
        self.notify.emit(f"润色启动失败:{error}")
