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

    def select_for_text(self, text: str) -> list[TerminologyEntry]:
        lowered = text.lower()
        matched: list[TerminologyEntry] = []
        for entry in self._entries.values():
            if not entry.enabled:
                continue
            if self._contains_term(lowered, entry.source_term.lower()):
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
        count = 0
        with Path(path).open(encoding="utf-8", newline="") as handle:
            for index, row in enumerate(csv.DictReader(handle)):
                try:
                    entry = TerminologyEntry(
                        id=f"csv-{Path(path).name}-{index}",
                        source_term=row["source_term"].strip(),
                        target_term=row["target_term"].strip(),
                        scope=TerminologyScope(row.get("scope") or "global"),
                        domain=row.get("domain") or "",
                        description=row.get("description") or "",
                        priority=int(row.get("priority") or 0),
                        enabled=(row.get("enabled") or "true").lower() != "false",
                    )
                except (KeyError, ValueError):
                    continue
                self._entries[entry.id] = entry
                count += 1
        return count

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
