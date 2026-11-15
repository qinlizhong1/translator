"""List and blockquote codecs.

Lists: every leaf item is a segment; rebuild locates each item by its
indent+marker prefix and replaces only the text after the marker, so the
marker characters and indentation are byte-preserved.

Quotes: rebuild maps child finals back onto the container's line ranges
(meta["rel_lines"], set by the parser) and re-applies each line's original
">" prefix pattern.
"""

import re

from tech_article_translator.core.exceptions import BlockStructureError
from tech_article_translator.models import DocumentNode, TranslatableSegment

_QUOTE_PREFIX = re.compile(r"^\s*(>\s?)+")
_LIST_LINE = re.compile(r"^(\s*)([-*+]|\d+[.)])(\s+)(.*)$")


class ListCodec:
    @staticmethod
    def _item_text(item: DocumentNode) -> str:
        first_line, *rest = item.raw.split("\n", 1)
        prefix_len = item.meta.get("indent", 0) + len(item.meta.get("marker", "")) + 1
        text = first_line[prefix_len:]
        if rest and rest[0]:
            text += "\n" + rest[0]
        return text

    def extract(self, items: list[DocumentNode]) -> list[TranslatableSegment]:
        return [
            TranslatableSegment(
                segment_id=f"{item.node_id}#it",
                node_id=item.node_id,
                text=self._item_text(item),
            )
            for item in items
        ]

    def rebuild(
        self,
        container_raw: str,
        items: list[DocumentNode],
        translations: dict[str, str],
    ) -> str:
        lines = container_raw.splitlines(keepends=True)
        item_shapes = {
            (item.meta.get("indent", 0), item.meta.get("marker", "")) for item in items
        }
        out: list[str] = []
        remaining = list(items)
        for line in lines:
            match = _LIST_LINE.match(line)
            line_is_item_shaped = (
                match is not None
                and (len(match.group(1)), match.group(2)) in item_shapes
            )
            if not line_is_item_shaped:
                out.append(line)
                continue
            position = next(
                (
                    index
                    for index, item in enumerate(remaining)
                    if self._line_belongs_to(line, item)
                ),
                None,
            )
            if position is None:
                # 行与所有剩余项的指纹都不匹配(解析扁平化错位等):
                # 保留原行、不写错内容;对应项等待后续行。
                out.append(line)
                continue
            item = remaining.pop(position)
            segment_id = f"{item.node_id}#it"
            if segment_id not in translations:
                raise BlockStructureError(f"missing translation for {segment_id}")
            indent = " " * item.meta.get("indent", 0)
            marker = item.meta.get("marker", "")
            separator = match.group(3)
            translated = translations[segment_id].rstrip("\n")
            out.append(f"{indent}{marker}{separator}{translated}{self._ending_of(line)}")
        if remaining:
            raise BlockStructureError(
                f"located {len(items) - len(remaining)} of {len(items)} list items; "
                f"unmatched: {[i.node_id for i in remaining]}"
            )
        return "".join(out)

    def _line_belongs_to(self, line: str, item: DocumentNode) -> bool:
        match = _LIST_LINE.match(line)
        if match is None:
            return False
        indent, marker, _, line_text = match.groups()
        if len(indent) != item.meta.get("indent", 0) or marker != item.meta.get("marker", ""):
            return False
        # 惰性续行项的 raw 含多行,指纹只认首行(标记行)文本;
        # 续行由 rebuild 原样保留。
        first_line = self._item_text(item).split("\n", 1)[0]
        return line_text.strip() == first_line.strip()

    @staticmethod
    def _ending_of(line: str) -> str:
        if line.endswith("\r\n"):
            return "\r\n"
        return "\n" if line.endswith("\n") else ""


class QuoteCodec:
    def rebuild(
        self,
        container_raw: str,
        children: list[DocumentNode],
        finals: list[str],
    ) -> str:
        if len(children) != len(finals):
            raise BlockStructureError(
                f"quote children ({len(children)}) != finals ({len(finals)})"
            )
        lines = container_raw.splitlines(keepends=True)
        out: list[str] = []
        cursor = 0
        for child, final in zip(children, finals):
            rel = child.meta.get("rel_lines")
            if rel is None:
                raise BlockStructureError(
                    f"child {child.node_id} lacks rel_lines metadata"
                )
            start, end = rel
            if not (cursor <= start <= end <= len(lines)):
                raise BlockStructureError(
                    f"child {child.node_id} rel_lines ({start}, {end}) out of range"
                )
            out.extend(lines[cursor:start])
            original = lines[start:end]
            prefixes = [QuoteCodec._prefix_of(line) for line in original]
            new_lines = final.splitlines(keepends=True)
            if original and not new_lines:
                raise BlockStructureError(
                    f"child {child.node_id} final is empty but original has content"
                )
            for index, new_line in enumerate(new_lines):
                prefix = prefixes[index] if index < len(prefixes) else (prefixes[-1] or "> ")
                out.append(prefix + new_line)
            cursor = end
        out.extend(lines[cursor:])
        return "".join(out)

    @staticmethod
    def _prefix_of(line: str) -> str:
        match = _QUOTE_PREFIX.match(line)
        return match.group(0) if match else ""
