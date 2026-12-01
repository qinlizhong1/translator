"""Factory must honor provider-page overrides (base_url/model from
app_settings['providers']) — the GUI saved them but nothing read them,
so every deepseek task silently ran the hardcoded default model."""

import json

import pytest

from tech_article_translator.providers import factory


@pytest.fixture
def with_deepseek_key(monkeypatch):
    import tech_article_translator.core.secrets as secrets_module

    monkeypatch.setattr(secrets_module, "get_api_key", lambda name: "sk-test")


class TestBuildProviderOverrides:
    def test_saved_model_overrides_default(self, with_deepseek_key):
        provider = factory.build_provider(
            "deepseek", base_url=None, model="deepseek-v4-pro"
        )
        assert provider.config.model == "deepseek-v4-pro"

    def test_saved_base_url_overrides_default(self, with_deepseek_key):
        provider = factory.build_provider(
            "deepseek", base_url="https://proxy.example.com", model=None
        )
        assert provider.config.api_base == "https://proxy.example.com"

    def test_no_overrides_keep_defaults(self, with_deepseek_key):
        provider = factory.build_provider("deepseek")
        assert provider.config.model == "deepseek-chat"

    def test_custom_provider_name_uses_openai_compatible(self, with_deepseek_key):
        provider = factory.build_provider(
            "myproxy", base_url="https://proxy.example.com/v1", model="gpt-test"
        )
        assert provider.config.api_base == "https://proxy.example.com/v1"
        assert provider.config.model == "gpt-test"
        assert provider.config.api_key == "sk-test"

    def test_custom_provider_without_key_raises_auth(self, monkeypatch):
        import tech_article_translator.core.secrets as secrets_module

        monkeypatch.setattr(secrets_module, "get_api_key", lambda name: None)
        from tech_article_translator.core.exceptions import ProviderError

        with pytest.raises(ProviderError, match="API Key"):
            factory.build_provider(
                "myproxy", base_url="https://proxy.example.com/v1", model="m"
            )


class TestConfiguredProvidersLoader:
    def test_loads_saved_entries_from_app_settings(self, tmp_path):
        import sqlite3

        db = tmp_path / "cfg.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT)"
        )
        conn.execute(
            "INSERT INTO app_settings VALUES ('providers', ?)",
            (
                json.dumps(
                    [
                        {
                            "name": "deepseek",
                            "base_url": "",
                            "model": "deepseek-v4-pro",
                        }
                    ]
                ),
            ),
        )
        conn.commit()
        conn.close()

        configured = factory.load_configured_providers(db)
        assert configured["deepseek"]["model"] == "deepseek-v4-pro"

    def test_missing_db_returns_empty(self, tmp_path):
        assert factory.load_configured_providers(tmp_path / "nope.sqlite3") == {}

    def test_build_provider_from_settings(self, tmp_path, with_deepseek_key):
        import sqlite3

        db = tmp_path / "cfg2.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT)"
        )
        conn.execute(
            "INSERT INTO app_settings VALUES ('providers', ?)",
            (json.dumps([{"name": "deepseek", "base_url": "", "model": "deepseek-v4-pro"}]),),
        )
        conn.commit()
        conn.close()

        provider = factory.build_provider_from_settings("deepseek", db)
        assert provider.config.model == "deepseek-v4-pro"

    def test_unknown_name_from_settings_falls_back_to_factory(self, tmp_path):
        provider = factory.build_provider_from_settings("mock", tmp_path / "nope.sqlite3")
        assert provider.name == "mock"


class TestUiWiring:
    def test_build_provider_static_reads_settings(self, tmp_path, monkeypatch):
        # 页面静态方法必须走 build_provider_from_settings,否则保存的模型仍被忽略
        import sqlite3

        import tech_article_translator.core.secrets as secrets_module
        from tech_article_translator.ui.pages.new_translation_page import (
            NewTranslationPage,
        )

        monkeypatch.setattr(secrets_module, "get_api_key", lambda name: "sk-test")
        db = tmp_path / "wire.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT)"
        )
        conn.execute(
            "INSERT INTO app_settings VALUES ('providers', ?)",
            (json.dumps([{"name": "deepseek", "base_url": "", "model": "deepseek-v4-pro"}]),),
        )
        conn.commit()
        conn.close()

        provider = NewTranslationPage._build_provider("deepseek", db_path=db)
        assert provider.config.model == "deepseek-v4-pro"


class TestMaxTokensOverride:
    def test_max_tokens_reaches_provider_config(self, with_deepseek_key):
        provider = factory.build_provider(
            "deepseek", max_output_tokens=4096
        )
        assert provider.config.max_output_tokens == 4096

    def test_max_tokens_absent_keeps_default(self, with_deepseek_key):
        provider = factory.build_provider("deepseek")
        assert provider.config.max_output_tokens == 8192

    def test_max_tokens_from_settings_entry(self, tmp_path, with_deepseek_key):
        import sqlite3

        db = tmp_path / "mt.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT)"
        )
        conn.execute(
            "INSERT INTO app_settings VALUES ('providers', ?)",
            (
                json.dumps(
                    [{"name": "deepseek", "base_url": "", "model": "", "max_tokens": 2048}]
                ),
            ),
        )
        conn.commit()
        conn.close()

        provider = factory.build_provider_from_settings("deepseek", db)
        assert provider.config.max_output_tokens == 2048


class TestModelOverride:
    def test_explicit_model_wins_over_saved_entry(self, tmp_path, with_deepseek_key):
        import sqlite3

        db = tmp_path / "model-override.sqlite3"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value_json TEXT)")
        conn.execute(
            "INSERT INTO app_settings VALUES ('providers', ?)",
            (json.dumps([{"name": "deepseek", "base_url": "", "model": "deepseek-chat"}]),),
        )
        conn.commit()
        conn.close()

        provider = factory.build_provider_from_settings("deepseek", db, model="deepseek-v4-pro")
        assert provider.config.model == "deepseek-v4-pro"
        # 不传覆盖时回退到保存的型号
        fallback = factory.build_provider_from_settings("deepseek", db)
        assert fallback.config.model == "deepseek-chat"

    def test_known_model_presets_available(self):
        presets = factory.KNOWN_PROVIDER_MODELS
        assert "deepseek-chat" in presets["deepseek"]
        assert "deepseek-reasoner" in presets["deepseek"]
        assert presets["openai"] and presets["glm"]

    def test_model_options_put_configured_first(self):
        options = factory.model_options("deepseek", configured="deepseek-v4-pro")
        assert options[0] == "deepseek-v4-pro"
        assert "deepseek-chat" in options
