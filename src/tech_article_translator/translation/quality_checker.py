"""Deterministic quality checks (spec 12.1): node alignment, order, and
structure preservation between the original and the translated document."""

from dataclasses import dataclass, field

from tech_article_translator.models import NodeType, ParsedDocument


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
    ) -> QualityReport:
        report = QualityReport()
        self._check_alignment(original, translated, report)
        return report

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
