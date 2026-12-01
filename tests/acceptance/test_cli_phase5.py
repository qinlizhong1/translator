"""Phase 5 acceptance: html import, fetch, image download, zip."""

import json
import socket
import zipfile

import httpx
import pytest
import respx
from httpx import Response

from tech_article_translator.main import main

HTML_DOC = """<html><head><title>Cache Guide</title></head><body>
<h1>Cache Guide</h1>
<p>Caches reduce latency <a href="https://example.com/x">here</a>.</p>
<img src="https://cdn.example.com/img.png" alt="i"/>
</body></html>
"""


@pytest.fixture(autouse=True)
def resolvable(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **k: [(None, None, None, "", ("93.184.216.34", 443))],
    )


class TestHtmlImport:
    def test_translate_html_input(self, tmp_path):
        source = tmp_path / "guide.html"
        source.write_text(HTML_DOC, encoding="utf-8")
        db = tmp_path / "html.sqlite3"
        out = tmp_path / "out"
        code = main([
            "translate", str(source), "-o", str(out),
            "--mock", "--db", str(db),
        ])
        assert code == 0
        text = next(out.glob("*.md")).read_text(encoding="utf-8")
        assert "Guide" in text.splitlines()[1]  # 标题行(mock 词典会替换 Cache)
        assert "https://example.com/x" in text
        assert "https://cdn.example.com/img.png" in text


class TestFetch:
    @respx.mock
    def test_fetch_saves_markdown(self, tmp_path, capsys):
        respx.get("https://site.example/guide").mock(
            return_value=Response(200, text=HTML_DOC)
        )
        out = tmp_path / "fetched.md"
        code = main(["fetch", "https://site.example/guide", "-o", str(out)])
        assert code == 0
        content = out.read_text(encoding="utf-8")
        assert "Cache Guide" in content
        assert "缓存" not in content  # fetch 不翻译
        assert "标题" in capsys.readouterr().out

    def test_fetch_private_url_refused(self, tmp_path):
        code = main(["fetch", "http://127.0.0.1/x", "-o", str(tmp_path / "x.md")])
        assert code == 1

    @respx.mock
    def test_fetch_without_output_uses_data_articles(self, tmp_path, monkeypatch):
        respx.get("https://site.example/guide").mock(
            return_value=Response(200, text=HTML_DOC)
        )
        monkeypatch.chdir(tmp_path)
        code = main(["fetch", "https://site.example/guide"])
        assert code == 0
        saved = list((tmp_path / "data" / "articles").glob("*.md"))
        assert saved and "Cache Guide" in saved[0].read_text(encoding="utf-8")


class TestImagesAndZip:
    @respx.mock
    def test_images_download_and_zip(self, tmp_path):
        respx.get("https://cdn.example.com/img.png").mock(
            return_value=Response(200, content=b"\x89PNG fake")
        )
        source = tmp_path / "doc.md"
        source.write_text(
            "# Guide\n\nBody with image.\n\n![i](https://cdn.example.com/img.png)\n",
            encoding="utf-8",
        )
        db = tmp_path / "img.sqlite3"
        out = tmp_path / "out"
        code = main([
            "translate", str(source), "-o", str(out),
            "--mock", "--db", str(db),
            "--images", "download", "--zip",
        ])
        assert code == 0
        images = list((out / "images").glob("img-*.png"))
        assert images, "downloaded file missing"
        final_md = next(out.glob("*.md")).read_text(encoding="utf-8")
        assert "cdn.example.com" not in final_md
        assert "images/img-" in final_md
        zip_path = out / "article.zip"
        assert zip_path.exists()
        with zipfile.ZipFile(zip_path) as zf:
            names = set(zf.namelist())
        assert any(n.endswith(".md") for n in names)
        assert any(name.startswith("images/") for name in names)

    def test_images_keep_by_default(self, tmp_path):
        source = tmp_path / "doc2.md"
        source.write_text("# T\n\nBody.\n\n![r](https://cdn.example.com/keep.png)\n", encoding="utf-8")
        out = tmp_path / "out2"
        code = main([
            "translate", str(source), "-o", str(out),
            "--mock", "--db", str(tmp_path / "keep.sqlite3"),
        ])
        assert code == 0
        assert "https://cdn.example.com/keep.png" in next(out.glob("*.md")).read_text(encoding="utf-8")
        assert not (out / "article.zip").exists()


class TestUiUrlFlow:
    def test_url_start_fetches_then_translates(self, qtbot):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage

        calls = []

        class FakeService:
            async def set_setting(self, key, value):
                pass

            async def get_setting(self, key, default=None):
                return default

            async def check_duplicate(self, url, task_type='translation'):
                return None

            async def fetch_url(self, url):
                calls.append(("fetch", url))
                from tech_article_translator.parsers.webpage_extractor import FetchedArticle

                return FetchedArticle(url=url, title="Fetched Title", markdown="# Fetched\n\nBody.")

            async def start_translation(self, **kwargs):
                calls.append(("start", kwargs["title_hint"], kwargs["text"][:10]))
                return "ok"

        class FakeBridge:
            def submit(self, factory, on_done=None, on_error=None):
                import asyncio

                result = asyncio.run(factory())
                calls.append(("bridge-result", result))
                if on_done:
                    on_done(result)

        page = NewTranslationPage(FakeService(), FakeBridge())
        qtbot.addWidget(page)
        page.url_input.setText("https://site.example/a")
        page.provider_combo.setCurrentText("Mock(测试)")
        page.start_button.click()

        fetch_calls = [c for c in calls if c[0] == "fetch"]
        start_calls_ = [c for c in calls if c[0] == "start"]
        assert fetch_calls == [("fetch", "https://site.example/a")]
        assert start_calls_ and start_calls_[0][1] == "Fetched Title"

    def test_provider_combo_has_glm(self, qtbot):
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from tech_article_translator.ui.pages.new_translation_page import NewTranslationPage

        class FakeService:
            pass

        page = NewTranslationPage(FakeService(), None)
        qtbot.addWidget(page)
        texts = [page.provider_combo.itemText(i) for i in range(page.provider_combo.count())]
        assert any("GLM" in text for text in texts)


class TestUrlLedger:
    @respx.mock
    def test_translate_url_completed_writes_ledger(self, tmp_path, monkeypatch):
        respx.get("https://site.example/guide").mock(
            return_value=Response(200, text=HTML_DOC)
        )
        monkeypatch.chdir(tmp_path)
        db = tmp_path / "ledger.sqlite3"
        code = main([
            "translate", "dummy-input.md", "--url", "https://site.example/guide",
            "-o", str(tmp_path / "out"), "--mock", "--db", str(db),
        ])
        assert code == 0
        ledger = (tmp_path / "data" / "url_history.tsv").read_text(encoding="utf-8")
        assert "https://site.example/guide" in ledger
