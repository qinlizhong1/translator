"""Single place that turns a provider name into a configured provider.

Overloads: the 模型配置 page persists base_url/model per name into
app_settings["providers"]; those values must actually reach the
provider instance (they used to be saved and silently ignored, so every
deepseek task ran the hardcoded default model)."""

import json
import sqlite3


# 各服务商的常用型号:任务页"具体模型"下拉的候选(可编辑,不穷举)
KNOWN_PROVIDER_MODELS = {
    "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
    "deepseek": ["deepseek-chat", "deepseek-reasoner", "deepseek-v4-pro"],
    "glm": ["glm-4-flash", "glm-4-plus", "glm-4.5-air", "glm-4.5"],
    "mock": ["mock"],
}


def build_provider(
    name: str,
    *,
    base_url: str | None = None,
    model: str | None = None,
    max_output_tokens: int | None = None,
):
    from tech_article_translator.core import secrets
    from tech_article_translator.core.config import ProviderConfig
    from tech_article_translator.providers.mock_provider import MockProvider

    if name == "mock":
        return MockProvider()
    if name in ("deepseek", "glm"):
        from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
        from tech_article_translator.providers.deepseek_provider import DeepSeekProvider
        from tech_article_translator.providers.glm_provider import GLMProvider

        cls = DeepSeekProvider if name == "deepseek" else GLMProvider
        display = {"deepseek": "DeepSeek", "glm": "智谱 GLM"}[name]
        if not secrets.get_api_key(name):
            raise ProviderError(
                ProviderErrorKind.AUTH,
                f"未配置 {display} API Key:config set-key {name} 或环境变量 TAT_{name.upper()}_API_KEY",
            )
        config = cls.make_config()
        config = config.model_copy(
            update={
                "api_base": base_url or config.api_base,
                "model": model or config.model,
                "max_output_tokens": max_output_tokens or config.max_output_tokens,
            }
        )
        return cls(config)
    if name == "openai":
        config = ProviderConfig.from_env("openai")
        if not config.api_key:
            config = config.model_copy(
                update={"api_key": secrets.get_api_key("openai")}
            )
        if not config.api_key:
            from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

            raise ProviderError(
                ProviderErrorKind.AUTH,
                "未配置 OpenAI API Key:config set-key openai 或环境变量 TAT_OPENAI_API_KEY",
            )
        config = config.model_copy(
            update={
                "api_base": base_url or config.api_base,
                "model": model or config.model,
                "max_output_tokens": max_output_tokens or config.max_output_tokens,
            }
        )
        return _openai(config)
    # 自定义名字:OpenAI 兼容协议 + 页面保存的 base_url + 钥匙串 Key
    from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind

    if not base_url:
        raise ProviderError(
            ProviderErrorKind.AUTH,
            f"自定义模型 {name} 需要在模型配置页填写 Base URL",
        )
    api_key = secrets.get_api_key(name)
    if not api_key:
        raise ProviderError(
            ProviderErrorKind.AUTH,
            f"未配置 {name} API Key:模型配置页填入或 config set-key {name}",
        )
    return _openai(
        ProviderConfig(
            name=name,
            api_base=base_url,
            api_key=api_key,
            model=model or name,
            max_output_tokens=max_output_tokens or 8192,
        )
    )


def _openai(config):
    from tech_article_translator.providers.openai_provider import OpenAIProvider

    return OpenAIProvider(config)


def load_configured_providers(db_path) -> dict[str, dict]:
    """Read app_settings["providers"] synchronously (UI provider
    construction happens before the async bridge is involved)."""
    from pathlib import Path

    path = Path(db_path)
    if not path.exists():
        return {}
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'providers'"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    if not row:
        return {}
    try:
        entries = json.loads(row[0])
    except (TypeError, ValueError):
        return {}
    return {
        entry.get("name", ""): entry
        for entry in entries
        if isinstance(entry, dict) and entry.get("name")
    }


def model_options(name: str, configured: str = "") -> list[str]:
    """该服务商的可选型号:配置页保存的默认型号置顶 + 内置常用清单。"""
    models: list[str] = []
    if configured:
        models.append(configured)
    for model in KNOWN_PROVIDER_MODELS.get(name, []):
        if model not in models:
            models.append(model)
    return models


def build_provider_from_settings(name: str, db_path, model: str | None = None):
    """build_provider merged with the 模型配置页 entry for this name.
    显式 model(任务页下拉选择/任务记录)优先于页面保存的默认型号。"""
    entry = load_configured_providers(db_path).get(name) or {}
    return build_provider(
        name,
        base_url=entry.get("base_url") or None,
        model=model or entry.get("model") or None,
        max_output_tokens=entry.get("max_tokens") or None,
    )
