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
