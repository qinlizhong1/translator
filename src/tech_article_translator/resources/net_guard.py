"""Shared network guard: scheme allowlist, SSRF checks (per-hop DNS
resolution), size caps, redirect limits (spec 四.3)."""

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_REDIRECTS = 5
ALLOWED_SCHEMES = {"http", "https"}


class NetGuardError(Exception):
    """Rejected by the guard (SSRF / scheme / limits)."""


class NetGuard:
    def validate_url(self, url: str) -> str:
        parsed = urlparse(url)
        if parsed.scheme not in ALLOWED_SCHEMES:
            raise NetGuardError(f"仅允许 http/https:{url}")
        host = parsed.hostname
        if not host:
            raise NetGuardError(f"URL 缺少主机名:{url}")
        if self._is_private_host(host):
            raise NetGuardError(f"禁止访问内网/本机地址:{host}")
        return url

    @staticmethod
    def is_private_ip(ip_text: str) -> bool:
        try:
            ip = ipaddress.ip_address(ip_text)
        except ValueError:
            return True  # unparseable → treat as unsafe
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_unspecified

    def _is_private_host(self, host: str) -> bool:
        # numeric forms (decimal/hex) normalize via ip_address directly
        try:
            normalized = ipaddress.ip_address(host)
        except ValueError:
            normalized = None
        if normalized is not None:
            return self.is_private_ip(str(normalized))
        if host == "localhost" or host.endswith(".localhost"):
            return True
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return True  # unresolvable → unsafe
        return any(self.is_private_ip(info[4][0]) for info in infos)

    async def checked_get(
        self,
        url: str,
        *,
        client: httpx.AsyncClient,
        timeout: float = DEFAULT_TIMEOUT,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_redirects: int = DEFAULT_MAX_REDIRECTS,
        headers: dict | None = None,
    ) -> httpx.Response:
        current = self.validate_url(url)
        for _hop in range(max_redirects + 1):
            response = await client.get(current, timeout=timeout, headers=headers)
            if response.has_redirect_location:
                location = response.headers.get("location", "")
                next_url = str(httpx.URL(current).join(location))
                current = self.validate_url(next_url)
                continue
            if response.status_code >= 400:
                raise NetGuardError(f"HTTP {response.status_code}:{current}")
            content_length = int(response.headers.get("content-length") or 0)
            if content_length > max_bytes:
                raise NetGuardError(f"响应超过 {max_bytes} 字节上限:{current}")
            if len(response.content) > max_bytes:
                raise NetGuardError(f"响应超过 {max_bytes} 字节上限:{current}")
            return response
        raise NetGuardError(f"重定向次数超过 {max_redirects}:{url}")
