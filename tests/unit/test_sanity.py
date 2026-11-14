from pathlib import Path

from tech_article_translator.core.config import AppSettings
from tech_article_translator.core.exceptions import TranslationAppError
from tech_article_translator.core.logger import setup_logging


def test_app_settings_creates_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    settings = AppSettings()
    assert isinstance(settings.data_dir, Path)
    assert settings.data_dir.is_dir()
    assert settings.log_level == "INFO"


def test_translation_app_error_is_exception():
    assert issubclass(TranslationAppError, Exception)


def test_setup_logging_creates_log_file(tmp_path):
    result = setup_logging(level="INFO", log_dir=tmp_path)
    assert result is None
    log_files = list(tmp_path.glob("*.log"))
    assert len(log_files) == 1
