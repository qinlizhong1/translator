"""StructureGuard: paragraph structure protection during polishing.

Hard constraint: paragraph count, node type sequence, and heading level
sequence must be identical between original and polished documents.
"""

from tech_article_translator.models import NodeType, ParsedDocument
from tech_article_translator.polishing.semantic_guard import (
    GuardResult,
    GuardViolation,
)


class StructureGuard:
    def check(
        self, original_doc: ParsedDocument, polished_doc: ParsedDocument
    ) -> GuardResult:
        violations: list[GuardViolation] = []

        orig_nodes = original_doc.top_level_nodes
        pol_nodes = polished_doc.top_level_nodes

        if len(orig_nodes) != len(pol_nodes):
            violations.append(
                GuardViolation(
                    "node_count",
                    f"顶层节点数不一致:原文 {len(orig_nodes)},润色后 {len(pol_nodes)}",
                    "",
                    "",
                )
            )
            return GuardResult(passed=False, violations=violations)

        orig_types = [n.node_type for n in orig_nodes]
        pol_types = [n.node_type for n in pol_nodes]
        if orig_types != pol_types:
            violations.append(
                GuardViolation(
                    "node_type_sequence",
                    f"节点类型序列不一致:原文 {[t.value for t in orig_types]},"
                    f"润色后 {[t.value for t in pol_types]}",
                    "",
                    "",
                )
            )
            return GuardResult(passed=False, violations=violations)

        orig_headings = [n for n in orig_nodes if n.node_type == NodeType.HEADING]
        pol_headings = [n for n in pol_nodes if n.node_type == NodeType.HEADING]
        for orig_h, pol_h in zip(orig_headings, pol_headings):
            orig_level = orig_h.meta.get("level", 0)
            pol_level = pol_h.meta.get("level", 0)
            if orig_level != pol_level:
                violations.append(
                    GuardViolation(
                        "heading_level",
                        f"标题层级变化:'{'#' * orig_level} {orig_h.raw.strip()}' → "
                        f"'{'#' * pol_level} {pol_h.raw.strip()}'",
                        orig_h.raw,
                        pol_h.raw,
                    )
                )

        return GuardResult(passed=not violations, violations=violations)
