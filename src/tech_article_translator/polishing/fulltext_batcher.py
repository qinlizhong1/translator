"""Fulltext deep polish: batching and batch input construction.

A batch is a contiguous run of top-level nodes sent to the model in one
call. H1/H2 headings open a new batch; a token budget forces earlier
splits so a single call never exceeds the model's comfortable window.
"""

import re
from dataclasses import dataclass, field

from tech_article_translator.models import DocumentNode, NodeType
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.inline_protector import InlineProtector

_CHINESE_RE = re.compile(r"[一-鿿]")
_PLACEHOLDER_NUM_RE = re.compile(r"⟦P(\d+)⟧")


@dataclass
class FulltextBatch:
    nodes: list[DocumentNode] = field(default_factory=list)


@dataclass
class BatchInput:
    text: str = ""
    live_nodes: list[DocumentNode] = field(default_factory=list)
    skipped_nodes: list[DocumentNode] = field(default_factory=list)
    block_map: dict[str, str] = field(default_factory=dict)
    inline_placeholders: dict[str, str] = field(default_factory=dict)


def build_batches(
    nodes: list[DocumentNode],
    estimator: TokenEstimator,
    max_tokens: int = 4000,
) -> list[FulltextBatch]:
    batches: list[FulltextBatch] = []
    current: list[DocumentNode] = []
    current_tokens = 0

    def flush():
        nonlocal current, current_tokens
        if current:
            batches.append(FulltextBatch(nodes=current))
        current = []
        current_tokens = 0

    for node in nodes:
        is_section_heading = (
            node.node_type == NodeType.HEADING and node.meta.get("level", 6) <= 2
        )
        if is_section_heading and current:
            flush()
        node_tokens = estimator.estimate(node.raw)
        if current and current_tokens + node_tokens > max_tokens:
            flush()
        current.append(node)
        current_tokens += node_tokens
    flush()
    return batches


def _is_live(node: DocumentNode) -> bool:
    return (
        node.node_type in (NodeType.HEADING, NodeType.PARAGRAPH)
        and node.is_translatable
    )


def _is_skippable_fragment(node: DocumentNode) -> bool:
    """Mirror per-node engine rules: pure-English nodes and sub-5-char
    non-heading fragments (Medium UI debris) are not polish targets."""
    text = node.raw.rstrip("\n")
    if not _CHINESE_RE.search(text):
        return True
    stripped_len = len(re.sub(r"\s|[#*\-|>`]", "", text))
    if node.node_type != NodeType.HEADING and stripped_len < 5:
        return True
    return False


def build_batch_input(batch: FulltextBatch, protector: InlineProtector) -> BatchInput:
    parts: list[str] = []
    live_nodes: list[DocumentNode] = []
    skipped_nodes: list[DocumentNode] = []
    block_map: dict[str, str] = {}
    inline_map: dict[str, str] = {}
    block_no = 0
    inline_no = 0

    for node in batch.nodes:
        if not _is_live(node):
            block_no += 1
            token = f"⟦B{block_no}⟧"
            block_map[token] = node.raw
            parts.append(token)
            continue
        if _is_skippable_fragment(node):
            skipped_nodes.append(node)
            continue
        protected = protector.protect(node.raw.rstrip("\n"))
        renumbered = protected.protected_text
        for token, value in protected.placeholders.items():
            match = _PLACEHOLDER_NUM_RE.fullmatch(token)
            new_token = f"⟦P{inline_no + int(match.group(1))}⟧"
            renumbered = renumbered.replace(token, new_token)
            inline_map[new_token] = value
        inline_no += len(protected.placeholders)
        parts.append(renumbered)
        live_nodes.append(node)

    return BatchInput(
        text="\n\n".join(parts),
        live_nodes=live_nodes,
        skipped_nodes=skipped_nodes,
        block_map=block_map,
        inline_placeholders=inline_map,
    )
