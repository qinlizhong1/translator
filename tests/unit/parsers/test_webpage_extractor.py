import httpx
import pytest
import respx
from httpx import Response

from tech_article_translator.parsers.webpage_extractor import (
    ExtractionError,
    WebpageExtractor,
)

PAGE_HTML = """
<html><head><title>How Caches Work</title></head><body>
<article>
<h1>How Caches Work</h1>
<p>Caches reduce memory latency significantly.</p>
<p>See <a href="https://example.com/spec">the spec</a>.</p>
<pre><code>load(addr)</code></pre>
<img src="https://example.com/img/cache.png" alt="cache"/>
</article>
</body></html>
"""


def no_proxy_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, follow_redirects=False)


@pytest.fixture(autouse=True)
def resolvable_site(monkeypatch):
    import socket

    def fake_getaddrinfo(host, *args, **kwargs):
        return [(None, None, None, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


class TestFetchArticle:
    @respx.mock
    async def test_extracts_markdown(self):
        respx.get("https://site.example/post").mock(
            return_value=Response(200, text=PAGE_HTML, headers={"content-type": "text/html"})
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        article = await extractor.fetch_article("https://site.example/post")
        assert article.title == "How Caches Work"
        assert "Caches reduce memory latency" in article.markdown
        assert "https://example.com/spec" in article.markdown

    @respx.mock
    async def test_non_200_raises_extraction_error(self):
        respx.get("https://site.example/404").mock(return_value=Response(404))
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        with pytest.raises(ExtractionError):
            await extractor.fetch_article("https://site.example/404")

    @respx.mock
    async def test_size_cap_aborts(self):
        respx.get("https://site.example/big").mock(
            return_value=Response(
                200,
                headers={"content-length": str(10 * 1024 * 1024)},
            )
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        with pytest.raises(ExtractionError):
            await extractor.fetch_article("https://site.example/big")

    @respx.mock
    async def test_redirect_limit(self):
        respx.get("https://site.example/hop").mock(
            return_value=Response(302, headers={"location": "https://site.example/next"})
        )
        respx.get("https://site.example/next").mock(
            return_value=Response(302, headers={"location": "https://site.example/hop"})
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        with pytest.raises(ExtractionError):
            await extractor.fetch_article("https://site.example/hop")

    @respx.mock
    async def test_redirect_to_private_blocked(self):
        respx.get("https://site.example/redir").mock(
            return_value=Response(302, headers={"location": "http://127.0.0.1:8080/x"})
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        with pytest.raises(ExtractionError):
            await extractor.fetch_article("https://site.example/redir")

    @respx.mock
    async def test_empty_body_suggests_manual_import(self):
        respx.get("https://site.example/empty").mock(
            return_value=Response(200, text="<html><body></body></html>")
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        with pytest.raises(ExtractionError) as exc_info:
            await extractor.fetch_article("https://site.example/empty")
        assert "HTML" in str(exc_info.value) or "Markdown" in str(exc_info.value)


class TestBrowserHeaders:
    @respx.mock
    async def test_fetch_sends_browser_user_agent(self):
        route = respx.get("https://site.example/ua").mock(
            return_value=Response(200, text=PAGE_HTML)
        )
        extractor = WebpageExtractor(client_factory=no_proxy_client)
        await extractor.fetch_article("https://site.example/ua")
        request = route.calls.last.request
        assert "Mozilla/5.0" in request.headers.get("user-agent", "")
        assert "text/html" in request.headers.get("accept", "")
