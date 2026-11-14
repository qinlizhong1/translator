"""Reassemble a document by rewriting top-level node line ranges.

Everything outside a translated node's line range — blank lines, gaps,
unparsed regions — keeps its original bytes. A document with no translated
content reassembles byte-for-byte identical to its source.
"""

from tech_article_translator.models import ParsedDocument


def reassemble(doc: ParsedDocument) -> str:
    lines = doc.source_text.splitlines(keepends=True)
    out: list[str] = []
    cursor = 0
    for node in doc.top_level_nodes:
        if node.line_start < 0 or node.line_end < 0:
            continue
        if not (cursor <= node.line_start <= node.line_end <= len(lines)):
            continue
        out.extend(lines[cursor : node.line_start])

        content = (
            node.translated_content if node.translated_content is not None else node.raw
        )
        content_lines = content.splitlines(keepends=True)
        last_original = lines[node.line_end - 1] if node.line_end > 0 else ""
        if last_original.endswith("\r\n"):
            original_ending = "\r\n"
        elif last_original.endswith("\n"):
            original_ending = "\n"
        else:
            original_ending = ""
        if (
            content_lines
            and original_ending
            and not content_lines[-1].endswith(("\r\n", "\n"))
        ):
            content_lines[-1] += original_ending
        out.extend(content_lines)
        cursor = node.line_end
    out.extend(lines[cursor:])
    return "".join(out)
