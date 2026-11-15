"""Local HTML import: Trafilatura first, BeautifulSoup fallback (spec 四.1)."""

from tech_article_translator.core.exceptions import ParseError


def html_to_markdown(html: str) -> str:
    """Soup-first: trafilatura 2.x markdown output is flat text, so the
    structure-aware conversion is primary; trafilatura is the fallback."""
    markdown = _via_soup(html)
    non_empty = [line for line in markdown.splitlines() if line.strip()]
    if len(markdown) < 20 or len(non_empty) < 2:
        markdown = _via_trafilatura(html) or markdown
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
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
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
            src = node.get("src", "")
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
            src = child.get("src", "")
            if src:
                parts.append(f"![{child.get('alt', '')}]({src})")
        elif child.name == "code":
            parts.append(f"`{child.get_text()}`")
        else:
            parts.append(child.get_text(" ", strip=True))
    return " ".join(part for part in parts if part)
