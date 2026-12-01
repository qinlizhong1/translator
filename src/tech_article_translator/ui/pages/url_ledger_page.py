"""URL 记录页:展示台账文件路径与只读预览,点击用 CotEditor 打开文件
(未安装时回退系统默认应用)。编辑发生在外部编辑器;查重每次都从磁盘
重读,外部保存后立即生效。"""

import subprocess

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class UrlLedgerPage(QWidget):
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge
        self.ledger_path = service.url_ledger.path.resolve()

        layout = QVBoxLayout(self)
        self.path_label = QLabel(f"台账文件:{self.ledger_path}")
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)
        layout.addWidget(QLabel("删除一行即可允许重新翻译/润色该 URL;一行一个 URL"))

        actions = QHBoxLayout()
        self.open_button = QPushButton("在编辑器中打开")
        self.refresh_button = QPushButton("刷新预览")
        actions.addWidget(self.open_button)
        actions.addWidget(self.refresh_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        layout.addWidget(self.preview, 1)

        self.open_button.clicked.connect(self.open_ledger_file)
        self.refresh_button.clicked.connect(self._load_preview)
        self._load_preview()

    def open_ledger_file(self) -> None:
        """确保文件存在后用 CotEditor 打开;未安装则回退系统默认应用。"""
        self.service.url_ledger.ensure_file()
        try:
            result = subprocess.run(
                ["open", "-a", "CotEditor", str(self.ledger_path)],
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            result = None
        if result is None or result.returncode != 0:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ledger_path)))
            self.notify.emit("未找到 CotEditor,已改用系统默认应用打开")

    def showEvent(self, event):  # noqa: N802 — Qt naming
        self._load_preview()
        super().showEvent(event)

    def _load_preview(self) -> None:
        if self.bridge is None:
            self._render(self.service.url_ledger.path.read_text(encoding="utf-8")
                         if self.service.url_ledger.path.exists() else "")
            return

        def factory():
            return self.service.get_url_ledger_text()

        self.bridge.submit(factory, self._render, lambda _e: None)

    def _render(self, text) -> None:
        self.preview.setPlainText(text or "")
