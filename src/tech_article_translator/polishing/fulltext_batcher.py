"""Fulltext deep polish: batching, batch input construction, and grafting
the rewritten output back onto the original node objects."""

import difflib
import re
from dataclasses import dataclass, field

from tech_article_translator.models import DocumentNode, NodeType
from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.inline_protector import InlineProtector

_CHINESE_RE = re.compile(r"[一-鿿]")
_PLACEHOLDER_NUM_RE = re.compile(r"⟦P(\d+)⟧")
_BLOCK_TOKEN_RE = re.compile(r"^⟦B(\d+)⟧$")
_HEADING_LINE_RE = re.compile(r"^#{1,6} ")
_ALIGN_THRESHOLD = 0.35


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
        # 单趟替换:逐 token str.replace 会链式污染(新编号撞上同节点内
        # 更大的旧编号时,先替换的成果会被再次改写)
        mapping = {
            token: f"⟦P{inline_no + int(_PLACEHOLDER_NUM_RE.fullmatch(token).group(1))}⟧"
            for token in protected.placeholders
        }
        renumbered = re.sub(
            r"⟦P\d+⟧",
            lambda match: mapping.get(match.group(0), match.group(0)),
            protected.protected_text,
        )
        inline_map.update(
            {new: protected.placeholders[old] for old, new in mapping.items()}
        )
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


@dataclass
class NodeUpdate:
    node_id: str
    content: str
    status: str = "completed"


def _norm_for_align(text: str) -> str:
    return re.sub(r"\W", "", text, flags=re.UNICODE)


def _parse_output_blocks(text: str) -> list[tuple[str, str]]:
    """Split model output into ordered blocks: H(heading line) / B(token) /
    P(paragraph). Blank lines separate paragraphs; soft line breaks inside
    a paragraph are preserved."""
    blocks: list[tuple[str, str]] = []
    para_lines: list[str] = []

    def flush():
        nonlocal para_lines
        if para_lines:
            blocks.append(("P", "\n".join(para_lines).strip()))
            para_lines = []

    for line in text.splitlines():
        stripped = line.strip()
        if _BLOCK_TOKEN_RE.match(stripped):
            flush()
            blocks.append(("B", stripped))
        elif _HEADING_LINE_RE.match(stripped):
            flush()
            blocks.append(("H", stripped))
        elif not stripped:
            flush()
        else:
            para_lines.append(line)
    flush()
    return blocks


def _align_paragraphs(
    sources: list[str], outputs: list[str]
) -> dict[int, list[int]]:
    """Map each source index to its output indices (split = several,
    merge = some sources get nothing, absorbed by a sibling)."""
    n, m = len(sources), len(outputs)
    if n == 0 or m == 0:
        return {i: [] for i in range(n)}

    if n == m:
        return {i: [i] for i in range(n)}

    pairs: list[tuple[float, int, int]] = []
    norm_sources = [_norm_for_align(s) for s in sources]
    norm_outputs = [_norm_for_align(o) for o in outputs]
    for i, ns in enumerate(norm_sources):
        for j, no in enumerate(norm_outputs):
            ratio = difflib.SequenceMatcher(None, ns, no).ratio()
            if ratio >= _ALIGN_THRESHOLD:
                pairs.append((ratio, i, j))
    pairs.sort(key=lambda t: (-t[0], t[1], t[2]))

    matched: dict[int, int] = {}
    used_outputs: set[int] = set()
    for _, i, j in pairs:
        if i in matched or j in used_outputs:
            continue
        matched[i] = j
        used_outputs.add(j)

    result: dict[int, list[int]] = {i: [] for i in range(n)}
    for i, j in matched.items():
        result[i].append(j)
    output_owner = {j: i for i, j in matched.items()}
    for j in range(m):
        if j in used_outputs:
            continue
        preceding = [jj for jj in output_owner if jj < j]
        if preceding:
            result[output_owner[max(preceding)]].append(j)
        else:
            first_input = min(result) if result else 0
            result[first_input].append(j)
    for indices in result.values():
        indices.sort()
    return result


def graft_batch_output(
    batch: FulltextBatch,
    batch_input: BatchInput,
    restored_output: str,
) -> list[NodeUpdate]:
    live_ids = {n.node_id for n in batch_input.live_nodes}
    skipped_ids = {n.node_id for n in batch_input.skipped_nodes}
    block_tokens = iter(batch_input.block_map)

    input_blocks: list[tuple[str, object]] = []
    for node in batch.nodes:
        if node.node_id in skipped_ids:
            continue
        if node.node_id in live_ids:
            kind = "H" if node.node_type == NodeType.HEADING else "P"
            input_blocks.append((kind, node))
        else:
            input_blocks.append(("B", next(block_tokens)))

    output_blocks = _parse_output_blocks(restored_output)
    updates: list[NodeUpdate] = []

    oi = 0
    ii = 0
    while ii < len(input_blocks):
        kind, payload = input_blocks[ii]
        if kind == "B":
            if oi >= len(output_blocks) or output_blocks[oi] != ("B", payload):
                raise ValueError(f"graft anchor mismatch at {payload}")
            oi += 1
            ii += 1
            continue
        if kind == "H":
            if oi >= len(output_blocks) or output_blocks[oi][0] != "H":
                raise ValueError(f"graft heading mismatch near {payload.node_id}")
            updates.append(
                NodeUpdate(payload.node_id, output_blocks[oi][1] + "\n")
            )
            oi += 1
            ii += 1
            continue
        # P: collect the run of consecutive paragraph sources
        sources: list[DocumentNode] = []
        while ii < len(input_blocks) and input_blocks[ii][0] == "P":
            sources.append(input_blocks[ii][1])
            ii += 1
        out_texts: list[str] = []
        while oi < len(output_blocks) and output_blocks[oi][0] == "P":
            out_texts.append(output_blocks[oi][1])
            oi += 1
        alignment = _align_paragraphs(
            [s.raw.rstrip("\n") for s in sources], out_texts
        )
        for index, source in enumerate(sources):
            owned = alignment.get(index, [])
            content = "\n\n".join(out_texts[j] for j in owned) if owned else ""
            updates.append(
                NodeUpdate(source.node_id, content + "\n" if content else "")
            )
    return updates
