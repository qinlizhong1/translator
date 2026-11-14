"""System settings page: style, chunk budget, export dir."""

import asyncio

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

STYLES = {"专业准确": "professional", "自然中文": "natural", "忠实原文": "faithful", "技术科普": "popular"}


class SettingsPage(QWidget):
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("系统设置"))

        form = QFormLayout()
        self.style_combo = QComboBox()
        self.style_combo.addItems(list(STYLES))
        form.addRow("默认风格", self.style_combo)

        self.target_tokens_spin = QSpinBox()
        self.target_tokens_spin.setRange(500, 60000)
        self.target_tokens_spin.setValue(2800)
        form.addRow("每段目标 Token", self.target_tokens_spin)

        self.export_dir_edit = QLineEdit()
        self.export_dir_edit.setPlaceholderText("data/exports")
        form.addRow("导出目录", self.export_dir_edit)

        self.db_path_label = QLabel("(只读)数据库路径在启动时确定")
        form.addRow("数据库", self.db_path_label)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.save_button = QPushButton("保存设置")
        actions.addStretch(1)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)
        layout.addStretch(1)

        self.save_button.clicked.connect(self._save)
        if self.bridge is not None:
            self.bridge.submit(self._load, self._render, lambda e: None)

    async def _load(self):
        return {
            "style": await self.service.get_setting("style", "professional"),
            "target_tokens": await self.service.get_setting("target_tokens", 2800),
            "export_dir": await self.service.get_setting("export_dir", ""),
        }

    def _render(self, values) -> None:
        for label, code in STYLES.items():
            if code == values.get("style"):
                self.style_combo.setCurrentText(label)
        self.target_tokens_spin.setValue(int(values.get("target_tokens", 2800)))
        self.export_dir_edit.setText(values.get("export_dir", "") or "")

    def _save(self) -> None:
        style = STYLES[self.style_combo.currentText()]
        tokens = self.target_tokens_spin.value()
        export_dir = self.export_dir_edit.text().strip()
        service = self.service

        async def do():
            await service.set_setting("style", style)
            await service.set_setting("target_tokens", tokens)
            if export_dir:
                await service.set_setting("export_dir", export_dir)
            return True

        if self.bridge is not None:
            self.bridge.submit(do, lambda _: self.notify.emit("设置已保存"), self._on_error)
        else:
            asyncio.run(do())
            self.notify.emit("设置已保存")

    def _on_error(self, error) -> None:
        self.notify.emit(f"设置保存失败:{error}")
