import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from tech_article_translator.ui.pages.providers_page import ProvidersPage  # noqa: E402
from tech_article_translator.ui.pages.settings_page import SettingsPage  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeService:
    def __init__(self):
        self.settings = {}
        self.stored_keys = {}
        self.connection_tests = []

    async def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    async def set_setting(self, key, value):
        self.settings[key] = value

    async def store_api_key(self, provider, key):
        self.stored_keys[provider] = key
        return True

    async def test_provider_connection(self, name, base_url, model):
        self.connection_tests.append((name, base_url, model))
        return "连接成功"


def fill(page, name="deepseek", base="https://api.deepseek.com", model="deepseek-chat", key="sk-123"):
    page.name_edit.setText(name)
    page.base_url_edit.setText(base)
    page.model_edit.setText(model)
    page.key_edit.setText(key)


def test_key_field_is_password_mode(qtbot):
    page = ProvidersPage(FakeService(), bridge=None)
    qtbot.addWidget(page)
    assert page.key_edit.echoMode() == QLineEdit.Password


def test_save_persists_provider_without_key_material(qtbot):
    service = FakeService()
    page = ProvidersPage(service, bridge=None)
    qtbot.addWidget(page)
    fill(page)
    page.save_button.click()

    providers = service.settings["providers"]
    assert providers == [{
        "name": "deepseek",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
    }]
    # key went to the secrets store, never into settings
    assert service.stored_keys == {"deepseek": "sk-123"}
    assert "api_key" not in str(providers)


def test_connection_button_reports_success(qtbot):
    service = FakeService()
    page = ProvidersPage(service, bridge=None)
    qtbot.addWidget(page)
    fill(page)
    page.test_button.click()
    assert service.connection_tests == [("deepseek", "https://api.deepseek.com", "deepseek-chat")]
    assert "连接成功" in page.status_label.text()


def test_default_provider_saved(qtbot):
    service = FakeService()
    page = ProvidersPage(service, bridge=None)
    qtbot.addWidget(page)
    fill(page)
    page.save_button.click()
    page.default_combo.setCurrentText("deepseek")
    page._save_default("deepseek")
    assert service.settings["default_provider"] == "deepseek"


def test_settings_page_roundtrip(qtbot):
    service = FakeService()
    page = SettingsPage(service, bridge=None)
    qtbot.addWidget(page)
    page.target_tokens_spin.setValue(3500)
    page.save_button.click()
    assert service.settings["target_tokens"] == 3500
    assert service.settings["style"] in ("professional", "natural", "faithful", "popular")
