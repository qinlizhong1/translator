"""Deterministic quality checks (spec 12.1): node alignment, order, and
structure preservation between the original and the translated document."""

import re
from collections import Counter
from dataclasses import dataclass, field

from tech_article_translator.models import NodeType, ParsedDocument

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_URL_RE = re.compile(r"https?://\S+")
# 连续 8 个以上英文单词 = 疑似整句漏翻(术语/专有名词不会连这么长)
_ENGLISH_RUN_RE = re.compile(r"[A-Za-z]+(?:\s+[A-Za-z]+){7,}")


@dataclass
class ValidationIssue:
    code: str
    severity: str  # "error" | "warning" | "info"
    node_id: str
    message: str


@dataclass
class QualityReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


class QualityChecker:
    def check(
        self,
        original: ParsedDocument,
        translated: ParsedDocument,
        manual_edits: set[str] | None = None,
        source_dir=None,
    ) -> QualityReport:
        report = QualityReport()
        self._check_alignment(original, translated, report)
        self._check_images(original, translated, report, source_dir)
        self._check_protected(original, translated, report, manual_edits or set())
        self._check_numbers(original, translated, report, manual_edits or set())
        self._check_english_residue(original, translated, report, manual_edits or set())
        return report

    @staticmethod
    def _final_content(node) -> str:
        return node.translated_content if node.translated_content is not None else node.raw

    def _check_numbers(
        self, original, translated, report, manual_edits: set[str]
    ) -> None:
        """数字是事实:原文出现的数字必须逐个出现在译文中(剥离 URL)。
        人工改写节点豁免(用户对内容负责)。"""
        translated_by_id = {n.node_id: n for n in translated.top_level_nodes}
        for original_node in original.top_level_nodes:
            target = translated_by_id.get(original_node.node_id)
            if target is None or not original_node.is_translatable:
                continue
            if target.node_id in manual_edits or target.is_manually_edited:
                continue
            source_numbers = Counter(
                _NUMBER_RE.findall(_URL_RE.sub("", original_node.raw))
            )
            final_numbers = Counter(
                _NUMBER_RE.findall(_URL_RE.sub("", self._final_content(target)))
            )
            if source_numbers != final_numbers:
                missing = source_numbers - final_numbers
                added = final_numbers - source_numbers
                # 与润色 L1 的分级语义一致:事实级数字(小数/≥3位)任何
                # 变化、或新增原文没有的数值 = 错误;记号级小整数仅计数
                # 下降(如"第 1 层/第 2 层"合并) = 警告
                hard_missing = {
                    v: c for v, c in missing.items() if "." in v or len(v) >= 3
                }
                soft_only = not hard_missing and not added
                detail = f"数字不一致:原文 {dict(source_numbers)},译文 {dict(final_numbers)}"
                if missing:
                    detail += f",丢失 {dict(missing)}"
                if added:
                    detail += f",新增 {dict(added)}"
                report.issues.append(
                    ValidationIssue(
                        code="number_mismatch",
                        severity="warning" if soft_only else "error",
                        node_id=target.node_id,
                        message=detail,
                    )
                )

    def _check_english_residue(
        self, original, translated, report, manual_edits: set[str]
    ) -> None:
        """连续长英文串 = 疑似整句漏翻,警告级(术语密集段落有合法长串)。"""
        translated_by_id = {n.node_id: n for n in translated.top_level_nodes}
        for original_node in original.top_level_nodes:
            target = translated_by_id.get(original_node.node_id)
            if target is None or not original_node.is_translatable:
                continue
            if target.node_id in manual_edits or target.is_manually_edited:
                continue
            final = _URL_RE.sub("", self._final_content(target))
            match = _ENGLISH_RUN_RE.search(final)
            if match:
                report.issues.append(
                    ValidationIssue(
                        code="english_residue",
                        severity="warning",
                        node_id=target.node_id,
                        message=f"疑似未翻译的英文片段:{match.group()[:60]}…",
                    )
                )

    def _check_protected(
        self,
        original: ParsedDocument,
        translated: ParsedDocument,
        report: QualityReport,
        manual_edits: set[str],
    ) -> None:
        final_by_id = {
            n.node_id: (n.translated_content if n.translated_content is not None else n.raw)
            for n in translated.nodes
        }
        kind_codes = {
            "code_block": "code_changed",
            "math_block": "math_changed",
            "mermaid_block": "mermaid_changed",
            "html_block": "html_changed",
        }
        original_by_type: dict[str, list] = {}
        for node in original.nodes:
            if node.parent_id is None:
                original_by_type.setdefault(node.node_type.value, []).append(node)
        translated_by_type: dict[str, list] = {}
        for node in translated.nodes:
            if node.parent_id is None:
                translated_by_type.setdefault(node.node_type.value, []).append(node)

        for kind, code in kind_codes.items():
            for original_node, translated_node in zip(
                original_by_type.get(kind, []), translated_by_type.get(kind, [])
            ):
                original_raw = original_node.raw
                translated_final = final_by_id.get(translated_node.node_id, "")
                if original_raw.rstrip("\n") == translated_final.rstrip("\n"):
                    continue
                if translated_node.node_id in manual_edits:
                    report.issues.append(
                        ValidationIssue(
                            code=f"manual_edit:{kind.split('_')[0]}",
                            severity="info",
                            node_id=translated_node.node_id,
                            message=f"受保护内容被人工修改({kind}),已记录",
                        )
                    )
                else:
                    report.issues.append(
                        ValidationIssue(
                            code=code,
                            severity="error",
                            node_id=translated_node.node_id,
                            message=f"{kind} 内容发生变化",
                        )
                    )

        original_links = self._ordered_links(original)
        translated_links = self._ordered_links(translated, final_by_id)
        if original_links != translated_links:
            report.issues.append(
                ValidationIssue(
                    code="link_target_changed",
                    severity="error",
                    node_id="-",
                    message=(
                        f"链接目标序列变化:原文 {original_links} vs 译文 {translated_links}"
                    ),
                )
            )

        for original_node, translated_node in zip(
            original_by_type.get("table", []), translated_by_type.get("table", [])
        ):
            original_dims = _table_dims(original_node.raw)
            translated_dims = _table_dims(
                final_by_id.get(translated_node.node_id, translated_node.raw)
            )
            if original_dims != translated_dims:
                report.issues.append(
                    ValidationIssue(
                        code="table_structure_changed",
                        severity="error",
                        node_id=translated_node.node_id,
                        message=f"表格结构变化:{original_dims} vs {translated_dims}",
                    )
                )

    @staticmethod
    def _ordered_links(doc: ParsedDocument, final_by_id: dict[str, str] | None = None) -> list[str]:
        from markdown_it import MarkdownIt

        md = MarkdownIt("gfm-like")
        targets: list[str] = []
        for node in doc.nodes:
            if node.parent_id is not None:
                continue
            content = (
                (final_by_id or {}).get(node.node_id, node.raw)
                if final_by_id is not None
                else node.raw
            )
            if not content.strip():
                continue
            for parsed in md.parse(content) or []:
                inline = parsed.children if parsed.type == "inline" else None
                if inline:
                    for token in inline:
                        if token.type == "link_open":
                            targets.append(token.attrs.get("href", ""))
        return targets

    def _check_images(
        self,
        original: ParsedDocument,
        translated: ParsedDocument,
        report: QualityReport,
        source_dir,
    ) -> None:
        from pathlib import Path

        original_images = [n for n in original.nodes if n.node_type == NodeType.IMAGE]
        translated_images = [n for n in translated.nodes if n.node_type == NodeType.IMAGE]
        if len(original_images) != len(translated_images):
            report.issues.append(
                ValidationIssue(
                    code="image_count_mismatch",
                    severity="error",
                    node_id="-",
                    message=f"图片数量不一致:原文 {len(original_images)},译文 {len(translated_images)}",
                )
            )
        for original_node, translated_node in zip(original_images, translated_images):
            original_url = original_node.meta.get("url", "")
            translated_url = translated_node.meta.get("url", "")
            if original_url != translated_url:
                report.issues.append(
                    ValidationIssue(
                        code="image_url_changed",
                        severity="error",
                        node_id=translated_node.node_id,
                        message=f"图片地址变化:{original_url} → {translated_url}",
                    )
                )
            original_alt = original_node.meta.get("alt", "")
            translated_alt = translated_node.meta.get("alt", "")
            if original_alt and not translated_alt:
                report.issues.append(
                    ValidationIssue(
                        code="image_alt_changed",
                        severity="warning",
                        node_id=translated_node.node_id,
                        message=f"图片替代文本被删除:{original_alt}",
                    )
                )
        if source_dir is not None:
            for node in translated_images:
                url = node.meta.get("url", "")
                if not url or url.startswith(("http://", "https://", "data:")) or url.startswith("/"):
                    continue
                if not (Path(source_dir) / url).exists():
                    report.issues.append(
                        ValidationIssue(
                            code="image_file_missing",
                            severity="warning",
                            node_id=node.node_id,
                            message=f"本地图片文件缺失:{url}",
                        )
                    )

    def _check_alignment(
        self, original: ParsedDocument, translated: ParsedDocument, report: QualityReport
    ) -> None:
        original_nodes = [n for n in original.nodes if n.parent_id is None]
        translated_nodes = [n for n in translated.nodes if n.parent_id is None]
        if len(original_nodes) != len(translated_nodes):
            report.issues.append(
                ValidationIssue(
                    code="node_count_mismatch",
                    severity="error",
                    node_id="-",
                    message=(
                        f"原文顶层节点 {len(original_nodes)} 个,译文 {len(translated_nodes)} 个"
                    ),
                )
            )

        by_type_original: dict[str, list] = {}
        by_type_translated: dict[str, list] = {}
        for node in original_nodes:
            by_type_original.setdefault(node.node_type.value, []).append(node)
        for node in translated_nodes:
            by_type_translated.setdefault(node.node_type.value, []).append(node)

        for node_type in set(by_type_original) | set(by_type_translated):
            left = by_type_original.get(node_type, [])
            right = by_type_translated.get(node_type, [])
            if len(left) != len(right):
                report.issues.append(
                    ValidationIssue(
                        code="node_count_mismatch",
                        severity="error",
                        node_id=left[0].node_id if left else "-",
                        message=f"{node_type} 数量不一致:原文 {len(left)},译文 {len(right)}",
                    )
                )
                continue
            for original_node, translated_node in zip(left, right):
                if node_type == "heading":
                    original_level = original_node.meta.get("level")
                    translated_level = translated_node.meta.get("level")
                    if original_level != translated_level:
                        report.issues.append(
                            ValidationIssue(
                                code="heading_level_changed",
                                severity="error",
                                node_id=translated_node.node_id,
                                message=(
                                    f"标题层级从 {original_level} 变为 {translated_level}:"
                                    f"{translated_node.raw.splitlines()[0][:50] if translated_node.raw else ''}"
                                ),
                            )
                        )
        # order check per full sequence of (type, index-within-type)
        original_sequence = [
            (n.node_type.value, i) for n, i in _typed_positions(original_nodes)
        ]
        translated_sequence = [
            (n.node_type.value, i) for n, i in _typed_positions(translated_nodes)
        ]
        if original_sequence != translated_sequence and original_nodes and translated_nodes:
            if not any(i.code == "node_count_mismatch" for i in report.issues):
                report.issues.append(
                    ValidationIssue(
                        code="node_order_changed",
                        severity="error",
                        node_id=translated_nodes[0].node_id,
                        message="顶层节点顺序发生变化",
                    )
                )


def _typed_positions(nodes):
    counters: dict[str, int] = {}
    for node in nodes:
        kind = node.node_type.value
        counters[kind] = counters.get(kind, 0) + 1
        yield node, counters[kind] - 1


def _table_dims(raw: str) -> list[int]:
    """Per-row cell counts read from the raw pipe skeleton (markdown-it pads
    truncated rows, so meta grids cannot detect missing cells)."""
    dims = []
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        if index == 1 or not line.strip().startswith("|"):
            continue
        pipes = [
            position
            for position, char in enumerate(line)
            if char == "|" and (position == 0 or line[position - 1] != "\\")
        ]
        dims.append(max(len(pipes) - 1, 0))
    return dims
