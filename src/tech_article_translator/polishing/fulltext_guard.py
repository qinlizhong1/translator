"""Fulltext post-hoc guard: validate a free rewrite instead of
constraining it. Placeholders byte-passthrough, heading level sequence,
chapter-level length ratio, and L1 numbers/units run on the output
AFTER the model has rewritten freely; failure triggers retry then
per-node fallback (never silent acceptance)."""

import re

from tech_article_translator.models import TerminologyEntry
from tech_article_translator.polishing.semantic_guard import (
    GuardResult,
    GuardViolation,
    SemanticGuardL1,
)

_BLOCK_LINE_RE = re.compile(r"^\s*⟦B(\d+)⟧\s*$", re.MULTILINE)
_ANY_PLACEHOLDER_RE = re.compile(r"⟦[^⟧]*⟧")
_HEADING_RE = re.compile(r"^(#{1,6}) ", re.MULTILINE)

_RATIO_MIN = 0.5
_RATIO_MAX = 2.0


def _live_text(text: str) -> str:
    text = _BLOCK_LINE_RE.sub("", text)
    return _ANY_PLACEHOLDER_RE.sub("", text)


def _block_tokens(text: str) -> list[str]:
    return [f"⟦B{m.group(1)}⟧" for m in _BLOCK_LINE_RE.finditer(text)]


def _heading_levels(text: str) -> list[int]:
    return [len(m.group(1)) for m in _HEADING_RE.finditer(text)]


class FulltextGuard:
    def __init__(self) -> None:
        self._l1 = SemanticGuardL1()

    def validate(
        self,
        model_input: str,
        model_output: str,
        terminology: list[TerminologyEntry] | None = None,
    ) -> GuardResult:
        violations: list[GuardViolation] = []
        terminology = terminology or []

        in_blocks = _block_tokens(model_input)
        out_blocks = _block_tokens(model_output)
        if in_blocks != out_blocks:
            violations.append(
                GuardViolation(
                    "block_placeholder",
                    f"块占位符不一致:输入 {in_blocks},输出 {out_blocks}",
                    model_input,
                    model_output,
                )
            )

        in_levels = _heading_levels(model_input)
        out_levels = _heading_levels(model_output)
        if in_levels != out_levels:
            violations.append(
                GuardViolation(
                    "heading_sequence",
                    f"标题层级序列不一致:输入 {in_levels},输出 {out_levels}",
                    model_input,
                    model_output,
                )
            )

        live_in = _live_text(model_input)
        live_out = _live_text(model_output)
        len_in = len(re.sub(r"\s", "", live_in))
        len_out = len(re.sub(r"\s", "", live_out))
        if len_in and (len_out < len_in * _RATIO_MIN or len_out > len_in * _RATIO_MAX):
            violations.append(
                GuardViolation(
                    "length_ratio",
                    f"活文本长度比例越界:输入 {len_in} 字,输出 {len_out} 字"
                    f"(允许 {_RATIO_MIN}x–{_RATIO_MAX}x)",
                    model_input,
                    model_output,
                )
            )

        l1 = self._l1.check(live_in, live_out, terminology)
        violations.extend(l1.violations)

        return GuardResult(passed=not violations, violations=violations)
