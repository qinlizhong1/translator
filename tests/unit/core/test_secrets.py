import logging

import pytest

from tech_article_translator.core import secrets as secrets_module


class FakeKeyring:
    def __init__(self, fail=False):
        self.store = {}
        self.fail = fail

    def set_password(self, service, username, password):
        if self.fail:
            raise RuntimeError("no keyring backend")
        self.store[(service, username)] = password

    def get_password(self, service, username):
        if self.fail:
            raise RuntimeError("no keyring backend")
        return self.store.get((service, username))

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("TAT_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("TAT_DEEPSEEK_API_KEY", raising=False)


class TestSecrets:
    async def test_store_and_get_roundtrip(self, monkeypatch):
        fake = FakeKeyring()
        monkeypatch.setattr(secrets_module.keyring, "set_password", fake.set_password)
        monkeypatch.setattr(secrets_module.keyring, "get_password", fake.get_password)
        secrets_module.store_api_key("openai", "sk-123")
        assert secrets_module.get_api_key("openai") == "sk-123"

    async def test_env_var_takes_precedence(self, monkeypatch):
        fake = FakeKeyring()
        monkeypatch.setattr(secrets_module.keyring, "set_password", fake.set_password)
        monkeypatch.setattr(secrets_module.keyring, "get_password", fake.get_password)
        secrets_module.store_api_key("openai", "sk-from-keychain")
        monkeypatch.setenv("TAT_OPENAI_API_KEY", "sk-from-env")
        assert secrets_module.get_api_key("openai") == "sk-from-env"

    async def test_keyring_failure_store_does_not_raise(self, monkeypatch):
        fake = FakeKeyring(fail=True)
        monkeypatch.setattr(secrets_module.keyring, "set_password", fake.set_password)
        secrets_module.store_api_key("openai", "sk-x")  # must not raise

    async def test_keyring_failure_get_returns_none_with_warning(
        self, monkeypatch, caplog
    ):
        fake = FakeKeyring(fail=True)
        monkeypatch.setattr(secrets_module.keyring, "get_password", fake.get_password)
        with caplog.at_level(logging.WARNING):
            assert secrets_module.get_api_key("openai") is None
        assert any("keyring" in record.message.lower() for record in caplog.records)

    async def test_delete(self, monkeypatch):
        fake = FakeKeyring()
        monkeypatch.setattr(secrets_module.keyring, "set_password", fake.set_password)
        monkeypatch.setattr(secrets_module.keyring, "get_password", fake.get_password)
        monkeypatch.setattr(secrets_module.keyring, "delete_password", fake.delete_password)
        secrets_module.store_api_key("deepseek", "sk-d")
        secrets_module.delete_api_key("deepseek")
        assert secrets_module.get_api_key("deepseek") is None

    async def test_service_isolation(self, monkeypatch):
        fake = FakeKeyring()
        monkeypatch.setattr(secrets_module.keyring, "set_password", fake.set_password)
        monkeypatch.setattr(secrets_module.keyring, "get_password", fake.get_password)
        secrets_module.store_api_key("openai", "sk-a")
        secrets_module.store_api_key("deepseek", "sk-b")
        assert secrets_module.get_api_key("openai") == "sk-a"
        assert secrets_module.get_api_key("deepseek") == "sk-b"
