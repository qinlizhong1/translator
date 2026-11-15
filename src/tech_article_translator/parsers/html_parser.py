"""Local HTML import: Trafilatura first (extracts only article body,
skips nav/footer/author cards), BeautifulSoup as fallback for pages
trafilatura can't parse."""

from tech_article_translator.core.exceptions import ParseError


def html_to_markdown(html: str) -> str:
    """Trafilatura-first: it strips Medium's nav, footer, recommendation
    cards, and author info — keeping only the actual article content.
    Soup fallback preserves structure for pages trafilatura misses."""
    if "_files/" in html:
        # 保存的完整网页:用 soup(CDN URL 恢复)
        markdown = _via_soup(html)
    else:
        # 优先 trafilatura(剔除导航/页脚/推荐);无结构时回退 soup
        markdown = _via_trafilatura(html)
        non_empty = [line for line in markdown.splitlines() if line.strip()]
        has_structure = any(
            l.lstrip().startswith(("#", "`", "|", "!", "- ", "* "))
            for l in non_empty
        )
        if len(non_empty) < 2 or not has_structure:
            markdown = _via_soup(html) or markdown
    if not markdown.strip():
        raise ParseError("HTML 中未找到可导入的正文内容")
    return markdown


def _via_trafilatura(html: str) -> str:
    import trafilatura

    try:
        return trafilatura.extract(
            html, output_format="markdown", include_links=True, include_images=True
        ) or ""
    except Exception:  # noqa: BLE001 — third-party surface
        return ""


def _via_soup(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "template"]):
        tag.decompose()
    # 只删除 <picture> 外的 <source>(避免 srcset 文本泄漏);
    # <picture> 内的 <source> 保留供 _img_url() CDN 恢复
    for tag in soup.find_all("source"):
        if tag.parent is None or tag.parent.name != "picture":
            tag.decompose()

    lines: list[str] = []

    def walk(node):
        name = getattr(node, "name", None)
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            level = int(name[1])
            lines.append("")
            lines.append("#" * level + " " + node.get_text(" ", strip=True))
            lines.append("")
            return
        if name == "p":
            lines.append(_inline(node))
            lines.append("")
            return
        if name == "pre":
            lines.append("```")
            lines.append(node.get_text())
            lines.append("```")
            lines.append("")
            return
        if name == "li":
            lines.append(f"- {_inline(node)}")
            return
        if name == "img":
            src = _img_url(node)
            alt = node.get("alt", "")
            if src:
                lines.append(f"![{alt}]({src})")
                lines.append("")
            return
        if isinstance(node, str):
            return
        for child in getattr(node, "children", []):
            walk(child)

    walk(soup.body or soup)
    return "\n".join(lines)


def _inline(node) -> str:
    parts = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child.strip())
        elif child.name == "a":
            href = child.get("href", "")
            text = child.get_text(" ", strip=True)
            parts.append(f"[{text}]({href})" if href else text)
        elif child.name == "img":
            src = _img_url(child)
            if src:
                parts.append(f"![{child.get('alt', '')}]({src})")
        elif child.name == "code":
            parts.append(f"`{child.get_text()}`")
        else:
            parts.append(child.get_text(" ", strip=True))
    return " ".join(part for part in parts if part)


def _img_url(tag) -> str:
    """Recover the original CDN URL for images saved as local _files/ paths.

    Chrome's "Save Complete" rewrites <img src> to local paths but leaves
    <picture><source srcset> and some data attributes intact. Priority:
    1. Sibling <source> srcset inside <picture> (non-webp preferred)
    2. The img's own srcset / data-srcset
    3. data-src attribute
    """
    src = tag.get("src", "")
    if not src or "_files/" not in src:
        return src

    # Chrome doesn't rewrite <source> srcset inside <picture>
    parent = tag.parent
    if parent is not None and parent.name == "picture":
        for source in parent.find_all("source"):
            url = _best_srcset_url(source.get("srcset", ""))
            if url:
                mime = source.get("type", "")
                if "webp" not in mime:
                    return url  # prefer non-webp (jpeg/png)

    for attr in ("srcset", "data-srcset"):
        url = _best_srcset_url(tag.get(attr, ""))
        if url:
            return url

    data_src = tag.get("data-src", "")
    if data_src and data_src.startswith("http"):
        return data_src

    return src


def _best_srcset_url(srcset: str) -> str:
    """Pick the highest-width http URL from a srcset string."""
    if not srcset:
        return ""
    best_url = ""
    best_width = 0
    for part in srcset.split(","):
        pieces = part.strip().split()
        if not pieces:
            continue
        url = pieces[0]
        width = 0
        if len(pieces) > 1 and pieces[1].endswith("w"):
            try:
                width = int(pieces[1].rstrip("w"))
            except ValueError:
                pass
        if width >= best_width and url.startswith("http"):
            best_url = url
            best_width = width
    return best_url


def extract_html_metadata(html: str) -> dict:
    """Extract original article URL and title from HTML metadata tags."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    url = ""
    title = ""
    author = ""

    canonical = soup.find("link", rel="canonical")
    if canonical and canonical.get("href"):
        url = canonical["href"]

    if not url:
        og_url = soup.find("meta", property="og:url")
        if og_url and og_url.get("content"):
            url = og_url["content"]

    og_title = soup.find("meta", property="og:title")
    if og_title and og_title.get("content"):
        title = og_title["content"]

    og_author = soup.find("meta", property="og:author") or soup.find("meta", attrs={"name": "author"})
    if og_author and og_author.get("content"):
        author = og_author["content"]

    if not url or not title:
        import json as _json
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = _json.loads(script.string or "")
                if isinstance(data, dict):
                    if not url and data.get("url"):
                        url = data["url"]
                    if not title and data.get("headline"):
                        title = data["headline"]
                    if not author and data.get("author"):
                        a = data["author"]
                        if isinstance(a, dict):
                            author = a.get("name", "")
                        elif isinstance(a, str):
                            author = a
            except (ValueError, TypeError):
                continue

    return {"url": url, "title": title, "author": author}
