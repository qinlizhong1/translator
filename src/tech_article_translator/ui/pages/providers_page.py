"""Provider configuration page (spec 15.6): provider list + CRUD form,
password-mode key, test connection, default provider. Keys only go to the
keychain."""

import asyncio

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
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
        self._providers: list[dict] = []

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("模型配置"))

        list_row = QHBoxLayout()
        self.provider_list = QListWidget()
        self.provider_list.setFixedWidth(220)
        self.provider_list.currentRowChanged.connect(self._load_selected)
        list_side = QVBoxLayout()
        self.delete_button = QPushButton("删除选中模型")
        list_side.addStretch(1)
        list_side.addWidget(self.delete_button)
        list_row.addWidget(self.provider_list)
        list_row.addLayout(list_side)
        layout.addLayout(list_row)

        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("如 deepseek / openai / glm")
        self.base_url_edit = QLineEdit()
        self.base_url_edit.setPlaceholderText("https://api.deepseek.com(留空用官方默认)")
        self.model_edit = QLineEdit()
        self.model_edit.setPlaceholderText("deepseek-v4-pro")
        self.max_tokens_spin = QSpinBox()
        self.max_tokens_spin.setRange(256, 128000)
        self.max_tokens_spin.setValue(8192)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("输入后保存到钥匙串,不回显、不入库;已存的留空即可")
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
        self.delete_button.clicked.connect(self._delete_selected)
        self.refresh()

    def refresh(self) -> None:
        if self.bridge is not None:
            self.bridge.submit(self._load, self._render, self._on_error)
        else:
            self._render(asyncio.run(self._load()))

    async def _load(self):
        providers = await self.service.get_setting("providers", [])
        default = await self.service.get_setting("default_provider", None)
        return providers, default

    def _render(self, payload) -> None:
        providers, default = payload
        self._providers = list(providers)

        self.provider_list.blockSignals(True)
        self.provider_list.clear()
        for item in providers:
            self.provider_list.addItem(
                f"{item['name']} · {item.get('model') or '(默认模型)'}"
            )
        self.provider_list.blockSignals(False)

        self.default_combo.blockSignals(True)
        self.default_combo.clear()
        for item in providers:
            self.default_combo.addItem(item["name"])
        if default:
            self.default_combo.setCurrentText(default)
        self.default_combo.blockSignals(False)

        # 表单回填:默认模型优先,否则第一个,让页面不再是一片空表单
        selected = next(
            (p for p in providers if p["name"] == default),
            providers[0] if providers else None,
        )
        if selected is not None:
            self._fill_form(selected)

    def _fill_form(self, item: dict) -> None:
        self.name_edit.setText(item.get("name", ""))
        self.base_url_edit.setText(item.get("base_url", "") or "")
        self.model_edit.setText(item.get("model", "") or "")
        self.max_tokens_spin.setValue(int(item.get("max_tokens") or 8192))

    def _load_selected(self, row: int) -> None:
        if 0 <= row < len(self._providers):
            self._fill_form(self._providers[row])

    def _collect(self) -> dict:
        return {
            "name": self.name_edit.text().strip(),
            "base_url": self.base_url_edit.text().strip(),
            "model": self.model_edit.text().strip(),
            "max_tokens": self.max_tokens_spin.value(),
        }

    def _save(self) -> None:
        config = self._collect()
        if not config["name"]:
            self.status_label.setText("名称不能为空")
            return
        key = self.key_edit.text().strip()
        service = self.service
        previous_default = self.default_combo.currentText()

        async def do():
            providers = await service.get_setting("providers", [])
            providers = [p for p in providers if p["name"] != config["name"]]
            providers.append(
                {
                    "name": config["name"],
                    "base_url": config["base_url"],
                    "model": config["model"],
                    "max_tokens": config["max_tokens"],
                }
            )
            await service.set_setting("providers", providers)
            if key:
                await service.store_api_key(config["name"], key)
            return providers, previous_default

        if self.bridge is not None:
            self.bridge.submit(do, self._render_after_save, self._on_error)
        else:
            self._render_after_save(asyncio.run(do()))
        self.key_edit.clear()

    def _render_after_save(self, payload) -> None:
        self._render(payload)
        self.status_label.setText("已保存")

    def _delete_selected(self) -> None:
        row = self.provider_list.currentRow()
        if not (0 <= row < len(self._providers)):
            self.status_label.setText("请先在列表中选择要删除的模型")
            return
        name = self._providers[row]["name"]
        service = self.service

        async def do():
            providers = await service.get_setting("providers", [])
            providers = [p for p in providers if p["name"] != name]
            await service.set_setting("providers", providers)
            return providers, None

        if self.bridge is not None:
            self.bridge.submit(do, self._render_after_save, self._on_error)
        else:
            self._render_after_save(asyncio.run(do()))
        self.status_label.setText(f"已删除 {name}(钥匙串中的 Key 未动,可在钥匙串访问中清理)")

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
