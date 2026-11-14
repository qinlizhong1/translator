"""ZIP packaging (spec 16.3): only after integrity passes."""

import logging
import zipfile
from pathlib import Path

logger = logging.getLogger("tech_article_translator.export.zip")


class ZipExporter:
    def pack(self, export_result, zip_path: Path | None = None) -> Path | None:
        if export_result.md_path is None:
            logger.error("integrity failed, refusing to zip")
            return None
        out_dir = export_result.md_path.parent
        target = Path(zip_path) if zip_path else out_dir / "article.zip"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(out_dir.rglob("*")):
                if path.is_file():
                    zf.write(path, path.relative_to(out_dir))
        return target
