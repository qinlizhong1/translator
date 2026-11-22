"""In-memory terminology store with scope precedence (SQLite lands in Phase 2).

Selection matches whole words/phrases case-insensitively; scope precedence
article > domain > global, then priority desc, then term length desc.
"""

import csv
import re
from pathlib import Path

from tech_article_translator.models import (
    TerminologyEntry,
    TerminologyScope,
    TranslationChunk,
)

_SCOPE_ORDER = {
    TerminologyScope.ARTICLE: 0,
    TerminologyScope.DOMAIN: 1,
    TerminologyScope.GLOBAL: 2,
}

_CSV_COLUMNS = [
    "source_term",
    "target_term",
    "scope",
    "domain",
    "description",
    "priority",
    "enabled",
]


class TerminologyManager:
    def __init__(self) -> None:
        self._entries: dict[str, TerminologyEntry] = {}

    def add(self, entry: TerminologyEntry) -> None:
        self._entries[entry.id] = entry

    def update(self, entry_id: str, **changes) -> None:
        current = self._entries.get(entry_id)
        if current is None:
            raise KeyError(f"unknown terminology entry: {entry_id}")
        self._entries[entry_id] = current.model_copy(update=changes)

    def remove(self, entry_id: str) -> None:
        self._entries.pop(entry_id, None)

    def list_entries(self, scope: TerminologyScope | None = None) -> list[TerminologyEntry]:
        entries = list(self._entries.values())
        if scope is not None:
            entries = [e for e in entries if e.scope == scope]
        return entries

    def detect_conflicts(self) -> list[tuple[TerminologyEntry, TerminologyEntry]]:
        by_scope_source: dict[tuple[str, str], list[TerminologyEntry]] = {}
        for entry in self._entries.values():
            key = (entry.scope.value, entry.source_term.lower())
            by_scope_source.setdefault(key, []).append(entry)
        conflicts = []
        for entries in by_scope_source.values():
            targets = {e.target_term for e in entries}
            if len(targets) > 1:
                conflicts.append((entries[0], entries[1]))
        return conflicts

    def select_for_text(
        self, text: str, *, match_target: bool = False
    ) -> list[TerminologyEntry]:
        """match_target=True 同时按译名匹配(润色场景:输入是中文,
        英文源词不会出现,术语表靠译名才能生效)。"""
        lowered = text.lower()
        matched: list[TerminologyEntry] = []
        for entry in self._entries.values():
            if not entry.enabled:
                continue
            if self._contains_term(lowered, entry.source_term.lower()) or (
                match_target
                and self._contains_term(lowered, entry.target_term.lower())
            ):
                matched.append(entry)

        best_by_term: dict[str, TerminologyEntry] = {}
        for entry in matched:
            key = entry.source_term.lower()
            current = best_by_term.get(key)
            if current is None or self._rank(entry) < self._rank(current):
                best_by_term[key] = entry

        return sorted(best_by_term.values(), key=self._rank)

    def snapshot_for_chunk(self, chunk: TranslationChunk) -> list[TerminologyEntry]:
        return self.select_for_text(chunk.source_text)

    @staticmethod
    def _contains_term(lowered_text: str, lowered_term: str) -> bool:
        pattern = r"(?<![a-z0-9_])" + re.escape(lowered_term) + r"(?![a-z0-9_])"
        return re.search(pattern, lowered_text) is not None

    @staticmethod
    def _rank(entry: TerminologyEntry) -> tuple[int, int, int]:
        return (
            _SCOPE_ORDER.get(entry.scope, 99),
            -entry.priority,
            -len(entry.source_term),
        )

    def import_csv(self, path: Path) -> int:
        """Tolerant import: standard 7-column header, alias headers
        (英文/中文/English/Chinese/…), or headerless two-column files."""
        file_path = Path(path)
        rows = list(csv.reader(_open_csv_text(file_path)))
        if not rows:
            return 0

        header_map = self._header_columns(rows[0])
        data_rows = rows[1:] if header_map else rows

        count = 0
        for index, fields in enumerate(data_rows):
            entry = self._row_to_entry(file_path, index, fields, header_map)
            if entry is None:
                continue
            self._entries[entry.id] = entry
            count += 1
        return count

    _COLUMN_ALIASES = {
        "source": {"source_term", "source", "英文", "english", "en", "原文"},
        "target": {"target_term", "target", "中文", "chinese", "zh", "cn", "译文"},
        "scope": {"scope", "作用域"},
        "domain": {"domain", "领域"},
        "description": {"description", "说明", "描述"},
        "priority": {"priority", "优先级"},
        "enabled": {"enabled", "启用"},
    }

    @classmethod
    def _header_columns(cls, first_row: list[str]) -> dict[str, int]:
        mapping: dict[str, int] = {}
        for column, cell in enumerate(first_row):
            key = cell.strip().lower()
            for field, aliases in cls._COLUMN_ALIASES.items():
                if key in aliases and field not in mapping:
                    mapping[field] = column
        if "source" not in mapping or "target" not in mapping:
            return {}
        return mapping

    def _row_to_entry(self, file_path, index, fields, header_map):
        def pick(field: str, default: str | None = None) -> str | None:
            if field in header_map:
                position = header_map[field]
                if position < len(fields):
                    return fields[position].strip()
            if not header_map and field in ("source", "target") and len(fields) == 2:
                return fields[0 if field == "source" else 1].strip()
            return default

        source = pick("source")
        target = pick("target")
        if not source or not target:
            return None
        try:
            return TerminologyEntry(
                id=f"csv-{file_path.name}-{index}",
                source_term=source,
                target_term=target,
                scope=TerminologyScope(pick("scope") or "global"),
                domain=pick("domain") or "",
                description=pick("description") or "",
                priority=int(pick("priority") or 0),
                enabled=(pick("enabled") or "true").lower() != "false",
            )
        except ValueError:
            return None

    def export_csv(self, path: Path, scope: TerminologyScope | None = None) -> int:
        entries = self.list_entries(scope=scope)
        with Path(path).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=_CSV_COLUMNS)
            writer.writeheader()
            for entry in entries:
                writer.writerow(
                    {
                        "source_term": entry.source_term,
                        "target_term": entry.target_term,
                        "scope": entry.scope.value,
                        "domain": entry.domain,
                        "description": entry.description,
                        "priority": entry.priority,
                        "enabled": str(entry.enabled).lower(),
                    }
                )
        return len(entries)


def _open_csv_text(file_path: Path):
    """Excel/WPS exports arrive as utf-8-sig or GBK; degrade gracefully."""
    import io

    raw = file_path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    return io.StringIO(text, newline="")


def overlay_analysis_terms(
    base: TerminologyManager, analysis
) -> TerminologyManager:
    """Task-scoped terminology view: user entries plus the analyzer's
    per-article suggestions. Suggestions lose to existing user entries
    (same source term), so the user's glossary always wins."""
    overlay = TerminologyManager()
    for entry in base.list_entries():
        overlay.add(entry)
    if analysis is None:
        return overlay
    known_sources = {e.source_term.lower() for e in base.list_entries()}
    for index, suggestion in enumerate(analysis.terminology):
        if not suggestion.source.strip() or not suggestion.target.strip():
            continue
        if suggestion.source.lower() in known_sources:
            continue
        overlay.add(
            TerminologyEntry(
                id=f"analysis-{index}",
                source_term=suggestion.source.strip(),
                target_term=suggestion.target.strip(),
                description=suggestion.description,
            )
        )
    return overlay
