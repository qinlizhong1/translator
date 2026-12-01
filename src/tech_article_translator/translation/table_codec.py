"""Table codec: translate cell-by-cell, rebuild the grid deterministically.

The alignment row and the pipe skeleton are never sent to the model; only
non-empty cell text becomes a segment, and rebuild restores padding so the
output stays a valid GFM table with identical dimensions.
"""

from tech_article_translator.core.exceptions import TableStructureError
from tech_article_translator.models import DocumentNode, TranslatableSegment


def _unescaped_pipe_positions(body: str) -> list[int]:
    # 与 markdown-it 的表格切分保持一致:代码段内的 | 同样是分隔符
    # (GFM 规定只有 \| 才是字面管道符),否则 grid 与 raw 边界错位
    return [
        i
        for i, char in enumerate(body)
        if char == "|" and (i == 0 or body[i - 1] != "\\")
    ]


class _Row:
    def __init__(self, line: str) -> None:
        self.ending = ""
        for candidate in ("\r\n", "\n"):
            if line.endswith(candidate):
                self.ending = candidate
                break
        body = line[: len(line) - len(self.ending)] if self.ending else line
        pipes = _unescaped_pipe_positions(body)
        if len(pipes) < 2:
            raise TableStructureError(f"table row lacks pipe delimiters: {body!r}")
        self.prefix = body[: pipes[0]]
        self.suffix = body[pipes[-1] + 1 :]
        self.tail = ""  # 截断保留的原始尾部(含起始管道符)
        self.cells: list[tuple[str, str, str]] = []
        for start, end in zip(pipes, pipes[1:]):
            content = body[start + 1 : end]
            stripped = content.strip()
            leading = content[: len(content) - len(content.lstrip())]
            trailing = content[len(leading) + len(stripped) :]
            self.cells.append((leading, stripped, trailing))
        self._body = body
        self._pipes = pipes

    @property
    def width(self) -> int:
        return len(self.cells)

    def truncate_to(self, columns: int) -> None:
        """GFM:超出表头宽度的单元格被渲染器忽略。丢弃多余单元格的
        结构化处理,但原样保留其字节,保证不丢内容。"""
        if columns >= self.width:
            return
        self.tail = self._body[self._pipes[columns]:]
        self.cells = self.cells[:columns]

    def replace(self, column: int, text: str) -> None:
        leading, _, trailing = self.cells[column]
        self.cells[column] = (leading, text, trailing)

    def render(self) -> str:
        inner = "|".join(f"{lead}{text}{trail}" for lead, text, trail in self.cells)
        if self.tail:
            return f"{self.prefix}|{inner}{self.tail}{self.ending}"
        return f"{self.prefix}|{inner}|{self.suffix}{self.ending}"


class TableCodec:
    def extract(self, node: DocumentNode) -> list[TranslatableSegment]:
        grid: list[list[str]] = node.meta.get("grid") or []
        segments: list[TranslatableSegment] = []
        for row_index, row in enumerate(grid):
            for column_index, cell in enumerate(row):
                if not cell.strip():
                    continue
                segments.append(
                    TranslatableSegment(
                        segment_id=f"{node.node_id}#r{row_index}c{column_index}",
                        node_id=node.node_id,
                        text=cell,
                    )
                )
        return segments

    def rebuild(self, node: DocumentNode, translations: dict[str, str]) -> str:
        grid: list[list[str]] = node.meta.get("grid") or []
        lines = node.raw.splitlines(keepends=True)
        if len(lines) != len(grid) + 1:
            raise TableStructureError(
                f"table {node.node_id}: expected {len(grid) + 1} raw lines, got {len(lines)}"
            )

        rendered: list[str] = []
        for line_index, raw_line in enumerate(lines):
            if line_index == 1:
                rendered.append(raw_line)  # alignment row, byte-identical
                continue
            grid_row = line_index if line_index == 0 else line_index - 1
            row = _Row(raw_line)
            cells = grid[grid_row]
            if row.width > len(cells):
                # 宽于表头的行:渲染器本就忽略多余单元格,保留其原始字节
                row.truncate_to(len(cells))
            elif row.width < len(cells):
                raise TableStructureError(
                    f"table {node.node_id} row {grid_row}: "
                    f"expected {len(cells)} columns, raw has {row.width}"
                )
            for column, cell in enumerate(cells):
                if not cell.strip():
                    continue
                segment_id = f"{node.node_id}#r{grid_row}c{column}"
                if segment_id not in translations:
                    raise TableStructureError(f"missing translation for {segment_id}")
                row.replace(column, translations[segment_id])
            rendered.append(row.render())
        return "".join(rendered)
