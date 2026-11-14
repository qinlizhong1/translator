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
