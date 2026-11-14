import httpx
import pytest
import respx
from httpx import Response

from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.resources.image_manager import ImageManager

PNG = b"\x89PNG\r\n\x1a\nfakeimage"


def no_proxy_factory():
    return httpx.AsyncClient(trust_env=False, follow_redirects=False)


@pytest.fixture(autouse=True)
def resolvable(monkeypatch):
    import socket

    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(None, None, None, "", ("93.184.216.34", 443))],
    )


class TestDownload:
    @respx.mock
    async def test_download_rewrites_standalone_and_inline(self, tmp_path):
        respx.get("https://cdn.example.com/a.png").mock(
            return_value=Response(200, content=PNG)
        )
        respx.get("https://cdn.example.com/b.jpg").mock(
            return_value=Response(200, content=PNG)
        )
        doc = MarkdownParser().parse(
            "# T\n\n![alt a](https://cdn.example.com/a.png)\n\n"
            "Text with ![alt b](https://cdn.example.com/b.jpg) inline.\n"
        )
        result = await ImageManager().download_remote_images(doc, tmp_path, client_factory=no_proxy_factory)

        assert len(result.copied) == 2
        files = sorted(path.name for path in (tmp_path / "images").iterdir())
        assert len(files) == 2
        assert files[0].startswith("a-") and files[0].endswith(".png")
        assert files[1].startswith("b-") and files[1].endswith(".jpg")
        # 引用改写:raw 与节点内容都不再含远程 URL
        assert "https://cdn.example.com/a.png" not in doc.nodes[1].raw
        assert "images/a-" in doc.nodes[1].raw and ".png" in doc.nodes[1].raw
        assert "images/b-" in doc.nodes[2].raw and ".jpg" in doc.nodes[2].raw

    @respx.mock
    async def test_failed_download_keeps_url_and_records(self, tmp_path):
        respx.get("https://cdn.example.com/gone.png").mock(return_value=Response(404))
        doc = MarkdownParser().parse("# T\n\n![x](https://cdn.example.com/gone.png)\n")
        result = await ImageManager().download_remote_images(doc, tmp_path, client_factory=no_proxy_factory)

        assert result.failed == ["https://cdn.example.com/gone.png"]
        assert "https://cdn.example.com/gone.png" in doc.nodes[1].raw  # 原样保留
        assert not (tmp_path / "images").exists() or not any((tmp_path / "images").iterdir())

    async def test_local_and_data_untouched(self, tmp_path):
        doc = MarkdownParser().parse(
            "# T\n\n![l](local.png)\n\n![d](data:image/png;base64,AAAA)\n"
        )
        result = await ImageManager().download_remote_images(doc, tmp_path, client_factory=no_proxy_factory)
        assert result.copied == [] and result.failed == []
        assert "local.png" in doc.nodes[1].raw

    @respx.mock
    async def test_size_cap_rejects(self, tmp_path):
        respx.get("https://cdn.example.com/huge.png").mock(
            return_value=Response(
                200, content=PNG, headers={"content-length": str(9 * 1024 * 1024)}
            )
        )
        doc = MarkdownParser().parse("# T\n\n![h](https://cdn.example.com/huge.png)\n")
        result = await ImageManager().download_remote_images(doc, tmp_path, client_factory=no_proxy_factory)
        assert result.failed == ["https://cdn.example.com/huge.png"]
        assert "https://cdn.example.com/huge.png" in doc.nodes[1].raw
