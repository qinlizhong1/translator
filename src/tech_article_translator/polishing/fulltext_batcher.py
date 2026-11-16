"""Fulltext deep polish: batching and batch input construction.

A batch is a contiguous run of top-level nodes sent to the model in one
call. H1/H2 headings open a new batch; a token budget forces earlier
splits so a single call never exceeds the model's comfortable window.
"""

from dataclasses import dataclass, field

from tech_article_translator.models import DocumentNode, NodeType
from tech_article_translator.providers.tokens import TokenEstimator


@dataclass
class FulltextBatch:
    nodes: list[DocumentNode] = field(default_factory=list)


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
