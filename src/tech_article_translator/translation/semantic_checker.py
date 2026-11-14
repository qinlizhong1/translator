"""AI semantic quality check (spec 12.2): suggestions only, never writes.

Each batch of aligned node pairs goes through one provider call; responses
must be structured {issues:[{node_id,type,source,current,suggestion,severity}]}.
Broken responses degrade to a low-severity check_failed marker instead of
aborting the run.
"""

import logging
from dataclasses import dataclass

from tech_article_translator.models import ParsedDocument, TerminologyEntry
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.translation.prompt_manager import PROMPT_MANAGER
from tech_article_translator.translation.response_parser import parse_json_payload

logger = logging.getLogger("tech_article_translator.translation.semantic")


@dataclass
class SemanticIssue:
    node_id: str
    type: str
    source: str
    current: str
    suggestion: str
    severity: str


class SemanticChecker:
    def __init__(self, provider: BaseLLMProvider, batch_size: int = 6) -> None:
        self.provider = provider
        self.batch_size = max(1, batch_size)

    async def check(
        self,
        original: ParsedDocument,
        translated: ParsedDocument,
        terminology: list[TerminologyEntry],
    ) -> list[SemanticIssue]:
        pairs = []
        translated_nodes = [
            n for n in translated.nodes if n.parent_id is None
        ]
        for original_node, translated_node in zip(
            [n for n in original.nodes if n.parent_id is None], translated_nodes
        ):
            if not original_node.is_translatable:
                continue
            final = (
                translated_node.translated_content
                if translated_node.translated_content is not None
                else translated_node.raw
            )
            if not final.strip():
                continue
            pairs.append(
                {
                    "node_id": translated_node.node_id,
                    "source": original_node.raw.rstrip("\n"),
                    "current": final.rstrip("\n"),
                }
            )

        issues: list[SemanticIssue] = []
        for start in range(0, len(pairs), self.batch_size):
            batch = pairs[start : start + self.batch_size]
            system, user = PROMPT_MANAGER.build_check(
                source="", translation="", terminology=terminology, batch_items=batch
            )
            raw = await self.provider.check_translation(system, user)
            issues.extend(self._parse(raw, batch))
        return issues

    def _parse(self, raw: str, batch: list[dict]) -> list[SemanticIssue]:
        try:
            payload = parse_json_payload(raw)
        except Exception as error:
            logger.warning("semantic check batch failed to parse: %s", error)
            return [
                SemanticIssue(
                    node_id=batch[0]["node_id"] if batch else "-",
                    type="check_failed",
                    source="",
                    current="",
                    suggestion=f"本批语义检查失败:{error}",
                    severity="low",
                )
            ]
        issues = []
        for item in payload.get("issues", []):
            if not isinstance(item, dict):
                continue
            issues.append(
                SemanticIssue(
                    node_id=str(item.get("node_id", "")),
                    type=str(item.get("type", "unknown")),
                    source=str(item.get("source", "")),
                    current=str(item.get("current", "")),
                    suggestion=str(item.get("suggestion", "")),
                    severity=str(item.get("severity", "low")),
                )
            )
        return issues
