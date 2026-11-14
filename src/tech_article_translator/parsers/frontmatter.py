"""YAML front matter separation (first block of the document only)."""

FENCE = "---"


def split_frontmatter(text: str) -> tuple[str | None, str]:
    """Split leading YAML front matter from the document body.

    Front matter is valid only when the first line is exactly ``---`` and a
    later line closes it with ``---``. Returns (frontmatter_raw, body) where
    frontmatter_raw includes both fence lines; (None, text) otherwise.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip("\r\n") != FENCE:
        return None, text

    for index in range(1, len(lines)):
        if lines[index].strip("\r\n") == FENCE:
            frontmatter = "".join(lines[: index + 1])
            body = "".join(lines[index + 1 :])
            return frontmatter, body
    return None, text
