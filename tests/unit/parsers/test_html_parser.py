import pytest

from tech_article_translator.core.exceptions import ParseError
from tech_article_translator.parsers.html_parser import html_to_markdown

HTML = """
<html><head><title>Doc</title><style>body{color:red}</style>
<script>alert('evil')</script></head><body>
<nav>menu junk</nav>
<h1>Caching Guide</h1>
<p>Caches make things <a href="https://example.com/x">faster</a>.</p>
<h2>Details</h2>
<p>More text here.</p>
<pre><code>load(addr)</code></pre>
<ul><li>one</li><li>two</li></ul>
<img src="images/pic.png" alt="pic"/>
</body></html>
"""


def test_extracts_core_elements():
    md = html_to_markdown(HTML)
    assert "# Caching Guide" in md
    assert "## Details" in md
    assert "https://example.com/x" in md and "faster" in md
    assert "load(addr)" in md
    assert "one" in md and "two" in md
    assert "images/pic.png" in md


def test_scripts_and_styles_removed():
    md = html_to_markdown(HTML)
    assert "alert" not in md
    assert "color:red" not in md
    assert "menu junk" not in md


def test_empty_html_raises():
    with pytest.raises(ParseError):
        html_to_markdown("<html><body><div></div></body></html>")


class TestImgSrcsetRecovery:
    def test_local_files_img_recovers_cdn_url_from_srcset(self):
        html = (
            '<html><body><h1>T</h1>'
            '<img src="./article_files/0_abc.png" '
            'srcset="https://cdn.example.com/max/640/0_abc.png 640w, '
            'https://cdn.example.com/max/1024/0_abc.png 1024w" '
            'alt="diagram"/>'
            '</body></html>'
        )
        md = html_to_markdown(html)
        assert "cdn.example.com/max/1024/0_abc.png" in md
        assert "_files/" not in md

    def test_local_files_img_recovers_from_data_src(self):
        html = (
            '<html><body><h1>T</h1>'
            '<img src="./article_files/img.png" '
            'data-src="https://cdn.example.com/original/img.png" '
            'alt="pic"/>'
            '</body></html>'
        )
        md = html_to_markdown(html)
        assert "cdn.example.com/original/img.png" in md
        assert "_files/" not in md

    def test_remote_src_kept_unchanged(self):
        html = '<html><body><h1>T</h1><img src="https://cdn.example.com/direct.png" alt="p"/></body></html>'
        md = html_to_markdown(html)
        assert "https://cdn.example.com/direct.png" in md

    def test_no_srcset_falls_back_to_local(self):
        html = '<html><body><h1>T</h1><img src="./article_files/local.png" alt="p"/></body></html>'
        md = html_to_markdown(html)
        assert "article_files/local.png" in md

    def test_inline_img_in_paragraph_also_recovers(self):
        html = (
            '<html><body><p>'
            'Text with <img src="./f_files/pic.png" '
            'srcset="https://cdn.example.com/max/800/pic.png 800w" '
            'alt="inline"/> inside.</p>'
            '</body></html>'
        )
        md = html_to_markdown(html)
        assert "cdn.example.com/max/800/pic.png" in md
        assert "_files/" not in md


class TestCandidatePostUrls:
    def test_tag_archives_do_not_outrank_post_url(self):
        from tech_article_translator.parsers.html_parser import _candidate_post_urls

        urls = {
            "https://colah.github.io/posts/2014-07-Understanding-Convolutions",
            "https://colah.github.io/posts/tags/convolutional_neural_networks.html",
            "https://colah.github.io/posts/tags/math.html",
            "https://colah.github.io/about.html",
            "https://colah.github.io/",
        }
        ranked = _candidate_post_urls(urls)
        assert ranked[0] == "https://colah.github.io/posts/2014-07-Understanding-Convolutions"

    def test_fragments_and_queries_stripped(self):
        from tech_article_translator.parsers.html_parser import _candidate_post_urls

        urls = {"https://blog.example.com/posts/my-post#fn3?utm=x"}
        assert _candidate_post_urls(urls) == ["https://blog.example.com/posts/my-post"]

    def test_assets_and_feeds_filtered(self):
        from tech_article_translator.parsers.html_parser import _candidate_post_urls

        urls = {
            "https://blog.example.com/sitemap.xml",
            "https://blog.example.com/favicon.ico",
            "https://blog.example.com/static/app.css",
            "https://blog.example.com/posts/real-post",
            "https://blog.example.com/author/john",
        }
        assert _candidate_post_urls(urls) == ["https://blog.example.com/posts/real-post"]


class _FakeResponse:
    def __init__(self, status_code, content_type):
        self.status_code = status_code
        self.headers = {"content-type": content_type}


class _FakeClient:
    head_map: dict = {}

    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def head(self, url):
        status, ctype = self.head_map.get(url, (404, "text/html"))
        return _FakeResponse(status, ctype)


class TestRecoverImageUrls:
    def _saved_page_html(self):
        return (
            '<html><head><link rel="canonical" href="https://colah.github.io/posts/2014-07-X"/></head><body>'
            '<a href="https://colah.github.io/posts/2014-07-X">permalink</a>'
            '<a href="https://colah.github.io/posts/tags/conv.html">tag</a>'
            '<a href="https://colah.github.io/posts/tags/math.html">tag</a>'
            '<h1>Post</h1>'
            '<img src="./post_files/ProbConv-fagb.png"/>'
            '<img src="./post_files/ProbConv-OnePath.png"/>'
            '<img src="./post_files/Wiki-BoxConvAnim.gif"/>'
            '</body></html>'
        )

    def test_recovers_public_urls_with_img_subdir(self, monkeypatch):
        import httpx

        from tech_article_translator.parsers.html_parser import recover_image_urls

        _FakeClient.head_map = {
            "https://colah.github.io/posts/2014-07-X/img/ProbConv-fagb.png": (200, "image/png"),
            "https://colah.github.io/posts/2014-07-X/img/ProbConv-OnePath.png": (200, "image/png"),
            "https://colah.github.io/posts/2014-07-X/img/Wiki-BoxConvAnim.gif": (404, "text/html"),
        }
        monkeypatch.setattr(httpx, "Client", _FakeClient)

        recovered = recover_image_urls(self._saved_page_html())
        assert recovered["./post_files/ProbConv-fagb.png"] == (
            "https://colah.github.io/posts/2014-07-X/img/ProbConv-fagb.png"
        )
        assert recovered["./post_files/ProbConv-OnePath.png"] == (
            "https://colah.github.io/posts/2014-07-X/img/ProbConv-OnePath.png"
        )

    def test_foreign_image_without_working_base_stays_local(self, monkeypatch):
        import httpx

        from tech_article_translator.parsers.html_parser import recover_image_urls

        _FakeClient.head_map = {
            "https://colah.github.io/posts/2014-07-X/img/ProbConv-fagb.png": (200, "image/png"),
            "https://colah.github.io/posts/2014-07-X/img/Wiki-BoxConvAnim.gif": (404, "text/html"),
        }
        monkeypatch.setattr(httpx, "Client", _FakeClient)

        recovered = recover_image_urls(self._saved_page_html())
        assert "./post_files/Wiki-BoxConvAnim.gif" not in recovered
