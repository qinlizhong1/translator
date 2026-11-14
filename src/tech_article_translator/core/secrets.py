"""API key storage: macOS Keychain first, environment variables fallback.

Keyring failures (missing backend, locked keychain, headless CI) degrade
gracefully to env-only mode — never crash the app over a secret store.
"""

import logging
import os

import keyring

logger = logging.getLogger("tech_article_translator.secrets")

SERVICE = "tech_article_translator"


def store_api_key(provider: str, key: str) -> bool:
    try:
        keyring.set_password(SERVICE, provider, key)
        logger.info("stored api key for provider %s in keychain", provider)
        return True
    except Exception as error:
        logger.warning("keyring unavailable, api key for %s NOT stored: %s", provider, error)
        return False


def get_api_key(provider: str) -> str | None:
    env_value = os.environ.get(f"TAT_{provider.upper()}_API_KEY")
    if env_value:
        return env_value
    try:
        return keyring.get_password(SERVICE, provider)
    except Exception as error:
        logger.warning("keyring read failed for %s: %s", provider, error)
        return None


def delete_api_key(provider: str) -> None:
    try:
        keyring.delete_password(SERVICE, provider)
    except Exception as error:
        logger.warning("keyring delete failed for %s: %s", provider, error)
