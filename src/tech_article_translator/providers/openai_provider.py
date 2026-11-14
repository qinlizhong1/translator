"""OpenAI-compatible provider (OpenAI official API first; DeepSeek/GLM
reuse it in Phase 5 with a different base_url)."""

import logging

from openai import (
    NOT_GIVEN,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    APIConnectionError,
    APIStatusError,
    RateLimitError,
    APITimeoutError,
)

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.core.exceptions import ProviderError, ProviderErrorKind
from tech_article_translator.providers.base import BaseLLMProvider

logger = logging.getLogger("tech_article_translator.providers.openai")


class OpenAIProvider(BaseLLMProvider):
    name = "openai"

    def __init__(self, config: ProviderConfig, http_client=None) -> None:
        super().__init__(config)
        client_kwargs = {}
        if http_client is not None:
            client_kwargs["http_client"] = http_client
        self._client = AsyncOpenAI(
            base_url=config.api_base or None,
            api_key=config.api_key or "not-configured",
            timeout=config.timeout,
            max_retries=0,
            **client_kwargs,
        )

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> str:
        try:
            response = await self._client.chat.completions.create(
                model=self.config.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_tokens=self.config.max_output_tokens,
                response_format={"type": "json_object"} if json_mode else NOT_GIVEN,
                extra_body=self.config.extra_params or None,
            )
        except AuthenticationError as error:
            raise ProviderError(ProviderErrorKind.AUTH, str(error)) from error
        except RateLimitError as error:
            retry_after = self._parse_retry_after(error)
            raise ProviderError(
                ProviderErrorKind.RATE_LIMIT, str(error), retry_after=retry_after
            ) from error
        except APITimeoutError as error:
            raise ProviderError(ProviderErrorKind.TIMEOUT, str(error)) from error
        except APIConnectionError as error:
            raise ProviderError(ProviderErrorKind.NETWORK, str(error)) from error
        except BadRequestError as error:
            message = str(error).lower()
            if "context" in message or "token" in message:
                raise ProviderError(ProviderErrorKind.CONTEXT_OVERFLOW, str(error)) from error
            raise ProviderError(ProviderErrorKind.INVALID_RESPONSE, str(error)) from error
        except APIStatusError as error:
            raise ProviderError(ProviderErrorKind.UNKNOWN, str(error)) from error

        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError(
                ProviderErrorKind.OUTPUT_TRUNCATED,
                f"model output truncated (finish_reason=length, model={self.config.model})",
            )
        content = choice.message.content
        if not content:
            raise ProviderError(
                ProviderErrorKind.INVALID_RESPONSE, "empty completion content"
            )
        return content

    async def translate(self, system: str, user: str) -> str:
        return await self.complete(system, user, json_mode=True)

    async def analyze_article(self, system: str, user: str) -> str:
        return await self.complete(system, user, json_mode=True)

    async def summarize_context(self, system: str, user: str) -> str:
        return await self.complete(system, user, json_mode=False)

    async def check_translation(self, system: str, user: str) -> str:
        return await self.complete(system, user, json_mode=True)

    @staticmethod
    def _parse_retry_after(error: RateLimitError) -> float | None:
        headers = getattr(getattr(error, "response", None), "headers", None)
        if not headers:
            return None
        value = headers.get("retry-after")
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
