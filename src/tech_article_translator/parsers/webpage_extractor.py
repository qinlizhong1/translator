"""Web article extraction (spec 四.3): guarded fetch + Trafilatura markdown.

Falling back to a friendly error asking the user to import HTML/Markdown
manually — never a stack trace.
"""

from dataclasses import dataclass

import httpx

from tech_article_translator.resources.net_guard import (
    NetGuard,
    NetGuardError,
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class ExtractionError(Exception):
    """Raised when a page cannot be extracted."""


@dataclass
class FetchedArticle:
    url: str
    title: str
    markdown: str
    author: str = ""
    published: str = ""


class WebpageExtractor:
    def __init__(self, client_factory=None) -> None:
        self.guard = NetGuard()
        self._client_factory = client_factory or (
            lambda: httpx.AsyncClient(trust_env=True, follow_redirects=False)
        )

    async def fetch_article(self, url: str) -> FetchedArticle:
        async with self._client_factory() as client:
            try:
                response = await self.guard.checked_get(
                    url, client=client, headers=BROWSER_HEADERS
                )
            except NetGuardError as error:
                raise ExtractionError(
                f"网页获取被拒绝:{error}。"
                "部分站点(如 Medium)会拦截程序抓取:请在浏览器打开该网址,"
                "Cmd+S 保存为 .html(格式选『网页,仅 HTML』),"
                "然后在新建翻译页选择该文件导入。"
            ) from error
        html = response.text
        return self.extract(url, html)

    def extract(self, url: str, html: str) -> FetchedArticle:
        import trafilatura

        try:
            markdown = (
                trafilatura.extract(
                    html, output_format="markdown",
                    include_links=True, include_images=True,
                )
                or ""
            )
            metadata = trafilatura.bare_extraction(html, with_metadata=True)
        except Exception as error:  # noqa: BLE001 — third-party surface
            raise ExtractionError(f"正文提取失败({error});请改为导入 HTML/Markdown") from error

        title = ""
        author = ""
        published = ""
        if metadata is not None:
            title = getattr(metadata, "title", "") or ""
            author = getattr(metadata, "author", "") or ""
            published = str(getattr(metadata, "date", "") or "")
        if not markdown.strip():
            raise ExtractionError("未能提取网页正文;请改为导入 HTML/Markdown")
        if not title:
            title = url.rstrip("/").rsplit("/", 1)[-1] or url
        return FetchedArticle(
            url=url, title=title, markdown=markdown, author=author, published=published
        )
