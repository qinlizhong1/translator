"""已处理文章的 URL 台账(data/url_history.tsv)。

文件是查重的权威来源,一行一个 URL(手动添加的 URL 也按归一化规则匹配)。
手动删除一行即可允许重新翻译/润色;# 开头行与空行被忽略。
"""

import logging
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger("tech_article_translator.resources.url_ledger")

_TRACKING_PARAMS = {"fbclid", "gclid", "ref"}
_HEADER = "# 已处理文章 URL 记录:一行一个 URL,删除一行即可允许重新处理\n"


def normalize_url(url: str) -> str:
    """归一化:scheme/host 小写、剥追踪参数与 fragment、去尾斜杠。
    记录与查重必须用同一函数,否则同一篇文章会被当成两个 URL。"""
    parts = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/")
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), "")
    )


class UrlLedger:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def ensure_file(self) -> None:
        """确保台账文件存在(带头注释):外部编辑器打开前调用。幂等。"""
        if self.path.exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(_HEADER, encoding="utf-8")

    def load(self) -> list[str]:
        """归一化后的 URL 列表(跳过注释与空行;坏行忽略不报错)。"""
        if not self.path.exists():
            return []
        urls: list[str] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            normalized = normalize_url(stripped)
            if normalized and normalized not in urls:
                urls.append(normalized)
        return urls

    def contains(self, url: str) -> bool:
        return normalize_url(url) in self.load()

    def record(self, url: str) -> None:
        """任务完成时追加 URL(幂等)。"""
        normalized = normalize_url(url)
        if not normalized or self.contains(normalized):
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.write_text(_HEADER, encoding="utf-8")
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(f"{normalized}\n")


def default_ledger() -> "UrlLedger":
    from tech_article_translator.core.config import get_settings

    return UrlLedger(get_settings().data_dir / "url_history.tsv")
