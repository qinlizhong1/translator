from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "deepseek": "deepseek-chat",
    "glm": "glm-4-flash",
    "mock": "mock",
}


class EngineConfig(BaseModel):
    style: str = "professional"
    max_attempts: int = 3
    retry_backoff_base: float = 2.0
    custom_prompt: str | None = None


class ProviderConfig(BaseModel):
    name: str
    api_base: str | None = None
    api_key: str | None = None
    model: str
    max_output_tokens: int = 8192
    timeout: float = 120.0
    max_retries: int = 3
    concurrency: int = 1
    extra_params: dict = {}

    @classmethod
    def from_env(cls, name: str) -> "ProviderConfig":
        import os

        prefix = f"TAT_{name.upper()}_"
        return cls(
            name=name,
            api_key=os.environ.get(f"{prefix}API_KEY") or None,
            api_base=os.environ.get(f"{prefix}BASE_URL") or None,
            model=os.environ.get(f"{prefix}MODEL") or _DEFAULT_MODELS.get(name, name),
        )


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TAT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Path("data")
    export_dir_name: str = "exports"
    log_level: str = "INFO"

    def model_post_init(self, __context) -> None:
        self.ensure_dirs()

    @property
    def export_dir(self) -> Path:
        return self.data_dir / self.export_dir_name

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def database_path(self) -> Path:
        return self.data_dir / "database" / "tat.sqlite3"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    settings = AppSettings()
    settings.ensure_dirs()
    return settings
