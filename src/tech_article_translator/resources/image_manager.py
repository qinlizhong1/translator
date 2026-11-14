"""Local image assets: copy into the export directory, relative paths kept
byte-identical (spec 11.2). Remote/base64 images are never touched here.
"""

import hashlib
import logging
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

    def collect_local_images(self, doc: ParsedDocument) -> list[str]:
        """All local relative image refs: standalone IMAGE nodes plus images
        inlined inside any node's raw markdown (token scan, not regex)."""
        urls: list[str] = []
        for node in doc.nodes:
            if node.node_type.value == "image":
                self._add_if_local(node.meta.get("url", ""), urls)
                continue
            if not node.raw.strip():
                continue
            parsed = self._md.parseInline(node.raw) or []
            children = parsed[0].children if parsed and parsed[0].type == "inline" else []
            for token in children or []:
                if token.type == "image":
                    self._add_if_local(token.attrs.get("src", ""), urls)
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
        for url in self.collect_local_images(doc):
            source_path = (Path(source_dir) / url).resolve()
            if not source_path.exists():
                logger.warning("local image missing, kept original reference: %s", url)
                result.missing.append(url)
                continue
            target_path = Path(output_dir) / url
            target_path.parent.mkdir(parents=True, exist_ok=True)
            if target_path.exists():
                if self._same_content(source_path, target_path):
                    continue
                target_path = self._next_available(target_path)
                result.renamed.append(str(target_path))
            target_path.write_bytes(source_path.read_bytes())
            result.copied.append((url, target_path))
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
