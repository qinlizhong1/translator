"""Local image assets: copy into the export directory, relative paths kept
byte-identical (spec 11.2). Remote/base64 images are never touched here.
"""

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from markdown_it import MarkdownIt

from tech_article_translator.models import ParsedDocument

logger = logging.getLogger("tech_article_translator.resources.images")

_NON_LOCAL_PREFIXES = ("http://", "https://", "data:")


@dataclass
class ImageCopyResult:
    copied: list[tuple[str, Path]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    renamed: list[str] = field(default_factory=list)


class ImageManager:
    def __init__(self) -> None:
        self._md = MarkdownIt("gfm-like")

    _MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")

    def collect_local_images(self, doc: ParsedDocument) -> list[str]:
        """All local relative image refs: IMAGE nodes + regex scan of raw text.

        Uses regex (not MarkdownIt token scan) because paths with apostrophes
        or spaces can break the Markdown parser's inline tokenization."""
        urls: list[str] = []
        for node in doc.nodes:
            if node.node_type.value == "image":
                self._add_if_local(node.meta.get("url", ""), urls)
                continue
            if not node.raw or not node.raw.strip():
                continue
            for match in self._MD_IMAGE_RE.finditer(node.raw):
                self._add_if_local(match.group(1), urls)
        return urls

    def collect_all_image_urls(self, doc) -> list[str]:
        """All image refs (local + remote) from IMAGE nodes and inline scans."""
        urls: list[str] = []
        for node in doc.nodes:
            if node.node_type.value == "image":
                url = node.meta.get("url", "")
                if url and url not in urls:
                    urls.append(url)
                continue
            if not node.raw.strip():
                continue
            parsed = self._md.parseInline(node.raw) or []
            children = parsed[0].children if parsed and parsed[0].type == "inline" else []
            for token in children or []:
                if token.type == "image":
                    url = token.attrs.get("src", "")
                    if url and url not in urls:
                        urls.append(url)
        return urls

    @staticmethod
    def _add_if_local(url: str, urls: list[str]) -> None:
        if not url or url.startswith(_NON_LOCAL_PREFIXES) or url.startswith("/"):
            return
        if url not in urls:
            urls.append(url)

    def copy_local_images(
        self,
        doc: ParsedDocument,
        source_dir: Path,
        output_dir: Path,
    ) -> ImageCopyResult:
        result = ImageCopyResult()
        output_dir.mkdir(parents=True, exist_ok=True)
        url_map = {}
        all_urls = self.collect_local_images(doc)
        logger.info("copy_local_images: %d local image refs found from %s", len(all_urls), source_dir)
        for url in all_urls:
            source_path = (Path(source_dir) / url).resolve()
            if not source_path.exists():
                logger.warning("local image missing, kept original reference: %s", url)
                result.missing.append(url)
                continue
            # 清理目标文件名(去空格/中文,加短哈希防重名,路径在 Markdown 中不被空格截断)
            import re as _re
            import hashlib as _hashlib
            
            url_norm = url.replace("\\", "/")
            stem = re.sub(r"[^A-Za-z0-9_-]", "", Path(url_norm).stem)[:40] or "img"
            suffix = Path(url_norm).suffix or ".png"
            stem = _re.sub(r"[^A-Za-z0-9_-]", "", Path(url_norm).stem)[:40] or "img"
            suffix = Path(url_norm).suffix or ".png"
            digest = _hashlib.sha256(url.encode()).hexdigest()[:6]
            clean_name = f"{stem}-{digest}{suffix}"
            target_path = Path(output_dir) / "images" / clean_name
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if not target_path.exists() or source_path.read_bytes() != target_path.read_bytes():
                target_path.write_bytes(source_path.read_bytes())
            result.copied.append((url, target_path))
            url_map[url] = f"images/{clean_name}"

        # rewrite doc references to clean paths (no spaces → Markdown-safe)
        if url_map:
            pattern = re.compile(
                "(" + "|".join(re.escape(u) for u in url_map) + ")"
            )
            for node in doc.nodes:
                new_raw = pattern.sub(lambda m: url_map[m.group(0)], node.raw)
                if new_raw != node.raw:
                    node.raw = new_raw
                    pass
                if node.translated_content:
                    new_tc = pattern.sub(
                        lambda m: url_map[m.group(0)], node.translated_content
                    )
                    if new_tc != node.translated_content:
                        node.translated_content = new_tc
        return result

    @staticmethod
    def _same_content(a: Path, b: Path) -> bool:
        return hashlib.sha256(a.read_bytes()).digest() == hashlib.sha256(b.read_bytes()).digest()

    @staticmethod
    def _next_available(path: Path) -> Path:
        stem, suffix = path.stem, path.suffix
        parent = path.parent
        counter = 2
        while True:
            candidate = parent / f"{stem}-{counter}{suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

    async def download_remote_images(
        self,
        doc,
        output_dir,
        *,
        client_factory=None,
        limit: int = 30,
        max_bytes: int | None = None,
    ) -> "ImageDownloadResult":
        """Spec 11.2-B: download remote images, rewrite references to local
        relative paths. Failures keep the original URL and are recorded."""
        import re
        from dataclasses import dataclass as _dataclass, field as _field
        from pathlib import Path as _Path

        import httpx as _httpx

        from tech_article_translator.resources.net_guard import NetGuard, NetGuardError

        @_dataclass
        class ImageDownloadResult:
            copied: list = _field(default_factory=list)
            failed: list = _field(default_factory=list)
            rewritten: int = 0

        result = ImageDownloadResult()
        guard = NetGuard()
        if client_factory is None:
            client_factory = lambda: _httpx.AsyncClient(trust_env=True, follow_redirects=False)  # noqa: E731

        urls = [
            url
            for url in self.collect_all_image_urls(doc)
            if url.startswith(("http://", "https://"))
        ][:limit]

        images_dir = _Path(output_dir) / "images"
        downloaded: dict[str, str] = {}
        async with client_factory() as client:
            for url in urls:
                try:
                    response = await guard.checked_get(url, client=client)
                    payload = response.content
                    if len(payload) > (max_bytes or 5 * 1024 * 1024):
                        raise NetGuardError("图片超过大小上限")
                    name = _safe_image_name(url)
                    images_dir.mkdir(parents=True, exist_ok=True)
                    (images_dir / name).write_bytes(payload)
                    downloaded[url] = f"images/{name}"
                    result.copied.append((url, images_dir / name))
                except NetGuardError:
                    result.failed.append(url)

        if downloaded:
            pattern = re.compile(
                "(" + "|".join(re.escape(u) for u in downloaded) + ")"
            )
            for node in doc.nodes:
                new_raw = pattern.sub(
                    lambda m: downloaded[m.group(0)], node.raw
                )
                if new_raw != node.raw:
                    node.raw = new_raw
                    node.translated_content = pattern.sub(
                        lambda m: downloaded[m.group(0)], node.translated_content
                    ) if node.translated_content else node.translated_content
                    pass
        return result


def _safe_image_name(url: str) -> str:
    import hashlib
    from pathlib import PurePosixPath
    from urllib.parse import urlparse

    suffix = PurePosixPath(urlparse(url).path).suffix.lower().lstrip(".")
    if suffix not in {"png", "jpg", "jpeg", "gif", "svg", "webp"}:
        suffix = "png"
    digest = hashlib.sha256(url.encode()).hexdigest()[:8]
    base = PurePosixPath(urlparse(url).path).stem or "image"
    base = re.sub(r"[^A-Za-z0-9_-]", "-", base)[:40] or "image"
    return f"{base}-{digest}.{suffix}"
