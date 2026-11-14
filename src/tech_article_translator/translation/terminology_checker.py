"""Terminology consistency checks (spec 12.2-4): the same source term must
map to the same Chinese translation across the whole article.

Limitation: Chinese variants that CONTAIN the required term as a substring
(缓存行 ⊂ 高速缓存行) cannot be distinguished; only variants that exclude
the required term are reported."""

import re

from tech_article_translator.models import ParsedDocument, TerminologyEntry
from tech_article_translator.translation.quality_checker import ValidationIssue


def _contains(lowered_text: str, lowered_term: str) -> bool:
    pattern = r"(?<![a-z0-9_])" + re.escape(lowered_term) + r"(?![a-z0-9_])"
    return re.search(pattern, lowered_text) is not None


class TerminologyConsistencyChecker:
    def check(
        self,
        original: ParsedDocument,
        translated: ParsedDocument,
        terminology: list[TerminologyEntry],
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        original_finals = [
            n.translated_content or n.raw
            for n in original.nodes
            if n.parent_id is None and n.translated_content is not None
        ]
        # pair by position: translatable top-level nodes in document order
        original_nodes = [n for n in original.nodes if n.parent_id is None]
        translated_nodes = [n for n in translated.nodes if n.parent_id is None]
        pairs = list(zip(original_nodes, translated_nodes))

        for entry in terminology:
            if not entry.enabled:
                continue
            term_original = entry.source_term.lower()
            term_target = entry.target_term
            containing_pairs = [
                (original_node, translated_node)
                for original_node, translated_node in pairs
                if _contains(original_node.raw.lower(), term_original)
            ]
            if len(containing_pairs) < 2:
                continue  # single occurrence cannot be inconsistent
            translations_seen: set[str] = set()
            missing = False
            for _original_node, translated_node in containing_pairs:
                final = (
                    translated_node.translated_content
                    if translated_node.translated_content is not None
                    else translated_node.raw
                )
                if term_target in final:
                    translations_seen.add(term_target)
                else:
                    missing = True
            if missing and not translations_seen:
                issues.append(
                    ValidationIssue(
                        code="terminology_missing",
                        severity="warning",
                        node_id=containing_pairs[0][1].node_id,
                        message=f"术语「{entry.source_term}」多次出现,均未使用规定译法「{term_target}」",
                    )
                )
            elif missing or len(translations_seen) > 1:
                issues.append(
                    ValidationIssue(
                        code="terminology_inconsistent",
                        severity="warning",
                        node_id=containing_pairs[0][1].node_id,
                        message=f"术语「{entry.source_term}」译法不一致(规定:{term_target})",
                    )
                )
        return issues
