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
        # 尝试恢复公网图片 URL(域名检测 + 路径推断)
        try:
            recovered = recover_image_urls(html)
            if recovered:
                markdown = rewrite_image_urls_in_markdown(markdown, recovered)
        except Exception:
            pass  # URL 恢复失败不影响正文转换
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


def _candidate_post_urls(urls, limit: int = 3) -> list[str]:
    """Rank cleaned URLs by path depth, excluding boilerplate pages.

    Tag/category archives and asset files can be deeper than the actual
    post URL, so pure depth sorting picks the wrong base for image
    recovery — filter them before ranking."""
    import re as _re

    boilerplate = _re.compile(
        r"(/tags?/|/categor(y|ies)/|/archives?/|/author/|/page/|/feed|/sitemap"
        r"|favicon|\.css|\.js|\.xml|\.ico|\.json|\.txt|\.woff)",
    )
    clean = set()
    for u in urls:
        c = u.split("#")[0].split("?")[0].rstrip("/")
        if c.startswith("http") and not boilerplate.search(c):
            clean.add(c)
    return sorted(clean, key=lambda u: len(u.split("/")), reverse=True)[:limit]


def recover_image_urls(html: str) -> dict[str, str]:
    """Recover public image URLs from saved-page HTML.

    Strategy:
    1. Detect source domain + blog post URL from absolute URLs in the HTML
    2. Reconstruct public URLs using the post URL as base + common image dir patterns
    3. Verify with HTTP HEAD requests
    """
    from bs4 import BeautifulSoup
    import re as _re
    import httpx as _httpx

    soup = BeautifulSoup(html, "html.parser")

    # 1. Collect all absolute URLs and group by domain
    all_urls = []
    for attr in ("src", "href"):
        for tag in soup.find_all(attrs={attr: True}):
            url = tag.get(attr, "")
            if url.startswith("http"):
                all_urls.append(url)

    # Also scan raw HTML for URLs not in src/href (inline CSS, etc.)
    for match in _re.finditer(r'https?://[a-zA-Z0-9._-]+/[^\s"\'<>]+', html[:100000]):
        all_urls.append(match.group())

    if not all_urls:
        return {}

    # Group by domain, skip non-source domains
    _SKIP = ("google", "facebook", "twitter", "analytics", "font", "jsdelivr", "unpkg", "cdnjs", "gstatic", "gravatar")
    domain_urls = {}
    for url in all_urls:
        match = _re.match(r"https?://([^/]+)(/.*)?", url)
        if not match:
            continue
        dom = match.group(1)
        if any(k in dom for k in _SKIP):
            continue
        domain_urls.setdefault(dom, set()).add(url)

    if not domain_urls:
        return {}

    # 2. Build candidate bases from the most-referenced domain(s)
    best_base_urls = []
    ranked = sorted(domain_urls.items(), key=lambda kv: len(kv[1]), reverse=True)
    for dom, urls in ranked[:2]:  # try top 2 domains
        for url in _candidate_post_urls(urls):
            best_base_urls.extend([
                f"{url}/img",
                f"{url}/images",
                url,  # some blogs keep images directly in the post dir
                f"{url}/assets/img",
                f"{url}/assets/images",
            ])
        best_base_urls.extend([
            f"https://{dom}/img",
            f"https://{dom}/images",
            f"https://{dom}/wp-content/uploads",
        ])

    # dedupe, keep order
    seen = set()
    bases = [b for b in best_base_urls if not (b in seen or seen.add(b))]

    # 3. Collect local _files/ image references
    local_images = {}
    for img in soup.find_all("img"):
        src = img.get("src", "")
        if not src or "_files/" not in src:
            continue
        filename = src.split("/")[-1]
        if filename:
            local_images[src] = filename

    if not local_images or not bases:
        return {}

    # 4. Per-image verification: try working base first, then remaining
    # bases (mixed-origin images like wiki GIFs live elsewhere)
    verified = {}
    working_base = None
    budget = 40  # bound total HEAD requests
    try:
        with _httpx.Client(timeout=5.0, follow_redirects=True) as client:
            for src, fname in local_images.items():
                if budget <= 0:
                    break
                order = ([working_base] if working_base else []) + [
                    b for b in bases if b != working_base
                ]
                for base in order:
                    if budget <= 0:
                        break
                    candidate = f"{base}/{fname}"
                    try:
                        resp = client.head(candidate)
                    except Exception:
                        budget -= 1
                        continue
                    budget -= 1
                    if resp.status_code == 200 and "image" in resp.headers.get("content-type", ""):
                        verified[src] = candidate
                        working_base = base
                        break
    except Exception:
        pass

    return verified


def rewrite_image_urls_in_markdown(markdown: str, url_map: dict[str, str]) -> str:
    """Replace local image paths with public URLs in markdown text."""
    import re as _re

    for local, public in url_map.items():
        markdown = markdown.replace(local, public)
    return markdown
