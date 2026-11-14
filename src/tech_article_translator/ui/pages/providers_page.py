"""Provider configuration page (spec 15.6): CRUD, password-mode key,
test connection, default provider. Keys only go to the keychain."""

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


class ProvidersPage(QWidget):
    notify = Signal(str)

    def __init__(self, service, bridge, parent=None):
        super().__init__(parent)
        self.service = service
        self.bridge = bridge

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("模型配置"))

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("如 deepseek / openai / 自定义名")
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("https://api.deepseek.com(留空用官方默认)")
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("deepseek-chat")
        self.max_tokens_spin = QSpinBox()
        self.max_tokens_spin.setRange(256, 128000)
        self.max_tokens_spin.setValue(8192)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("输入后保存到钥匙串,不回显、不入库")
        form.addRow("名称", self.name_edit)
        form.addRow("Base URL", self.base_url_edit)
        form.addRow("模型", self.model_edit)
        form.addRow("最大输出 Token", self.max_tokens_spin)
        form.addRow("API Key", self.key_edit)
        layout.addLayout(form)

        actions = QHBoxLayout()
        self.save_button = QPushButton("保存配置")
        self.test_button = QPushButton("测试连接")
        actions.addWidget(self.save_button)
        actions.addWidget(self.test_button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.default_combo = QComboBox()
        self.default_combo.currentTextChanged.connect(self._save_default)
        form.addRow("默认模型", self.default_combo)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)
        layout.addStretch(1)

        self.save_button.clicked.connect(self._save)
        self.test_button.clicked.connect(self._test_connection)
        if self.bridge is not None:
            self.bridge.submit(self._load, self._render, lambda e: None)

    async def _load(self):
        providers = await self.service.get_setting("providers", [])
        default = await self.service.get_setting("default_provider", None)
        return providers, default

    def _render(self, payload) -> None:
        providers, default = payload
        self.default_combo.blockSignals(True)
        self.default_combo.clear()
        for item in providers:
            self.default_combo.addItem(item["name"])
        if default:
            self.default_combo.setCurrentText(default)
        self.default_combo.blockSignals(False)

    def _collect(self) -> dict:
        return {
            "name": self.name_edit.text().strip(),
            "base_url": self.base_url_edit.text().strip(),
            "model": self.model_edit.text().strip(),
            "max_output_tokens": self.max_tokens_spin.value(),
        }

    def _save(self) -> None:
        config = self._collect()
        if not config["name"]:
            self.status_label.setText("名称不能为空")
            return
        key = self.key_edit.text().strip()
        service = self.service

        async def do():
            providers = await service.get_setting("providers", [])
            providers = [p for p in providers if p["name"] != config["name"]]
            providers.append(
                {
                    "name": config["name"],
                    "base_url": config["base_url"],
                    "model": config["model"],
                }
            )
            await service.set_setting("providers", providers)
            if key:
                await service.store_api_key(config["name"], key)
            return providers

        if self.bridge is not None:
            self.bridge.submit(do, self._render_after_save, self._on_error)
        else:
            self._render_after_save(asyncio.run(do()))
        self.key_edit.clear()

    def _render_after_save(self, providers) -> None:
        self._render((providers, None))
        self.status_label.setText("已保存")

    def _save_default(self, name: str) -> None:
        if not name:
            return
        if self.bridge is not None:
            self.bridge.submit(
                lambda: self.service.set_setting("default_provider", name),
                lambda _: None,
                self._on_error,
            )
        else:
            asyncio.run(self.service.set_setting("default_provider", name))

    def _test_connection(self) -> None:
        config = self._collect()
        key = self.key_edit.text().strip()
        service = self.service

        async def do():
            if key:
                await service.store_api_key(config["name"], key)
            return await service.test_provider_connection(
                config["name"], config["base_url"], config["model"]
            )

        if self.bridge is not None:
            self.bridge.submit(do, self._show_result, self._on_error)
        else:
            self._show_result(asyncio.run(do()))

    def _show_result(self, message: str) -> None:
        self.status_label.setText(message)

    def _on_error(self, error) -> None:
        self.status_label.setText(f"失败:{error}")
