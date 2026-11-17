"""SemanticGuard L1: deterministic technical accuracy protection.

Zero-cost checks that catch the most common "fluent but wrong" polishing
errors: changed numbers, removed negations, dropped conditions, shifted
quantifiers. L1 failure → the polished segment is rejected, original kept.
"""

import re
from dataclasses import dataclass, field
from collections import Counter

from tech_article_translator.models import TerminologyEntry

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
# 单位字母必须紧跟数字才算单位;否则英文冠词 "a" 会被按安培误计数
_UNIT_RE = re.compile(
    r"\d\s*(ms|s|ns|μs|us|GB|MB|KB|TB|GHz|MHz|Hz|KB/s|MB/s|GB/s|%|W|V|A|nm|μm)\b",
    re.IGNORECASE,
)
_NEGATION_WORDS = {"不", "无", "没有", "非", "未", "别", "勿", "防止", "避免", "不能", "不会"}
_CONDITION_WORDS = {"仅当", "除非", "必须", "只有", "才", "如果", "若", "一旦", "当且仅当"}
_CAUSAL_WORDS = {"因为", "由于", "导致", "所以", "因此", "从而", "致使", "以至于"}
_QUANTIFIER_MAP = {
    "universal": {"所有", "全部", "每个", "任何", "一切", "总是"},
    "partial": {"部分", "有些", "某些", "通常", "可能", "有时", "往往"},
    "never": {"从不", "绝不", "永不"},
}


@dataclass
class GuardViolation:
    check: str
    detail: str
    original: str
    polished: str


# 数字/单位 = 硬拒绝;否定/条件/因果/量词 = 警告(润色中正常变化)
# 术语 = 警告
_BLOCKING_CHECKS = {"numbers", "units"}


@dataclass
class GuardResult:
    passed: bool = True
    violations: list[GuardViolation] = field(default_factory=list)
    warnings: list[GuardViolation] = field(default_factory=list)


class SemanticGuardL1:
    def check(
        self,
        original_text: str,
        polished_text: str,
        terminology: list[TerminologyEntry],
    ) -> GuardResult:
        violations: list[GuardViolation] = []
        violations.extend(self._check_numbers(original_text, polished_text))
        violations.extend(self._check_units(original_text, polished_text))
        violations.extend(self._check_negation(original_text, polished_text))
        violations.extend(self._check_conditions(original_text, polished_text))
        violations.extend(self._check_causality(original_text, polished_text))
        violations.extend(self._check_quantifiers(original_text, polished_text))
        violations.extend(self._check_terms(original_text, polished_text, terminology))

        blocking = [v for v in violations if v.check in _BLOCKING_CHECKS]
        warnings = [v for v in violations if v.check not in _BLOCKING_CHECKS]
        return GuardResult(
            passed=not blocking,
            violations=blocking,
            warnings=warnings,
        )

    @staticmethod
    def _check_numbers(original: str, polished: str) -> list[GuardViolation]:
        # 剥离 URL 中的数字(日期/ID 等不属于正文技术数据)
        import re as _re

        _URL_RE = _re.compile(r"https?://\S+")
        orig_clean = _URL_RE.sub("", original)
        pol_clean = _URL_RE.sub("", polished)

        def hard_soft(text: str) -> tuple[Counter, Counter]:
            hard: Counter = Counter()
            soft: Counter = Counter()
            for match in _NUMBER_RE.finditer(text):
                num = match.group()
                if "." in num or len(num) >= 3:
                    hard[num] += 1  # 事实级数字:小数/百分位/≥3位(年份、量级)
                else:
                    soft[num] += 1  # 记号级数字:层编号、序号等
            return hard, soft

        orig_hard, orig_soft = hard_soft(orig_clean)
        pol_hard, pol_soft = hard_soft(pol_clean)
        violations: list[GuardViolation] = []

        if orig_hard != pol_hard:
            missing = orig_hard - pol_hard
            added = pol_hard - orig_hard
            detail = f"事实数字不一致:原文 {dict(orig_hard)},润色后 {dict(pol_hard)}"
            if missing:
                detail += f",丢失 {dict(missing)}"
            if added:
                detail += f",新增 {dict(added)}"
            violations.append(GuardViolation("numbers", detail, original, polished))
            return violations

        # 记号级数字:新增原文没有的数值 = 幻觉,硬拒;
        # 计数下降(重写时合并引用,如"第 1 层与第 2 层"→"前两层")只警告
        new_values = {
            v: c for v, c in (pol_soft - orig_soft).items() if v not in orig_hard
        }
        if new_values:
            violations.append(
                GuardViolation(
                    "numbers",
                    f"新增原文没有的数字:{dict(new_values)}",
                    original,
                    polished,
                )
            )
        dropped = orig_soft - pol_soft
        if dropped:
            violations.append(
                GuardViolation(
                    "numbers_soft",
                    f"记号级数字计数下降(引用合并,非事实丢失):{dict(dropped)}",
                    original,
                    polished,
                )
            )
        return violations

    @staticmethod
    def _check_units(original: str, polished: str) -> list[GuardViolation]:
        import re as _re

        _URL_RE = _re.compile(r"https?://\S+")
        orig_clean = _URL_RE.sub("", original)
        pol_clean = _URL_RE.sub("", polished)
        orig_units = Counter(m.group(1).lower() for m in _UNIT_RE.finditer(orig_clean))
        pol_units = Counter(m.group(1).lower() for m in _UNIT_RE.finditer(pol_clean))
        if orig_units != pol_units:
            return [
                GuardViolation(
                    "units",
                    f"单位不一致:原文 {dict(orig_units)},润色后 {dict(pol_units)}",
                    original,
                    polished,
                )
            ]
        return []

    @staticmethod
    def _count_words(text: str, words: set[str]) -> Counter:
        counter = Counter()
        for word in words:
            count = text.count(word)
            if count > 0:
                counter[word] = count
        return counter

    def _check_negation(self, original: str, polished: str) -> list[GuardViolation]:
        orig_count = sum(self._count_words(original, _NEGATION_WORDS).values())
        pol_count = sum(self._count_words(polished, _NEGATION_WORDS).values())
        if pol_count != orig_count:
            direction = "减少" if pol_count < orig_count else "增加"
            return [
                GuardViolation(
                    "negation",
                    f"否定词{direction}:原文 {orig_count} 个,润色后 {pol_count} 个",
                    original,
                    polished,
                )
            ]
        return []

    def _check_conditions(self, original: str, polished: str) -> list[GuardViolation]:
        orig_count = sum(self._count_words(original, _CONDITION_WORDS).values())
        pol_count = sum(self._count_words(polished, _CONDITION_WORDS).values())
        if pol_count < orig_count:
            return [
                GuardViolation(
                    "conditions",
                    f"条件词减少:原文 {orig_count} 个,润色后 {pol_count} 个",
                    original,
                    polished,
                )
            ]
        return []

    def _check_causality(self, original: str, polished: str) -> list[GuardViolation]:
        orig_count = sum(self._count_words(original, _CAUSAL_WORDS).values())
        pol_count = sum(self._count_words(polished, _CAUSAL_WORDS).values())
        if pol_count < orig_count:
            return [
                GuardViolation(
                    "causality",
                    f"因果连接词减少:原文 {orig_count} 个,润色后 {pol_count} 个",
                    original,
                    polished,
                )
            ]
        return []

    def _check_quantifiers(self, original: str, polished: str) -> list[GuardViolation]:
        violations = []
        for category, words in _QUANTIFIER_MAP.items():
            orig_count = sum(self._count_words(original, words).values())
            pol_count = sum(self._count_words(polished, words).values())
            if orig_count > 0 and pol_count == 0:
                violations.append(
                    GuardViolation(
                        "quantifiers",
                        f"量词({category})消失:原文 {orig_count} 个,润色后 0 个",
                        original,
                        polished,
                    )
                )
            elif orig_count == 0 and pol_count > 0:
                violations.append(
                    GuardViolation(
                        "quantifiers",
                        f"量词({category})新增:原文 0 个,润色后 {pol_count} 个",
                        original,
                        polished,
                    )
                )
        return violations

    @staticmethod
    def _check_terms(
        original: str, polished: str, terminology: list[TerminologyEntry]
    ) -> list[GuardViolation]:
        violations = []
        for entry in terminology:
            if not entry.enabled:
                continue
            chars_present = all(
                c in polished for c in entry.target_term if not c.isspace()
            )
            if entry.target_term in original and entry.target_term not in polished and not chars_present:
                violations.append(
                    GuardViolation(
                        "terminology",
                        f"术语「{entry.source_term}」的译名「{entry.target_term}」在润色后消失",
                        original,
                        polished,
                    )
                )
        return violations


class SemanticGuardL2:
    """AI semantic check: detect technical meaning drift that L1 can't."""

    def __init__(self, provider) -> None:
        self.provider = provider

    async def check(
        self, original: str, polished: str, terminology=None
    ) -> list[dict]:
        system = (
            "你是技术准确性审查专家。对比润色前后的文本,检查是否存在:"
            "技术含义改变、因果关系颠倒、条件丢失、范围扩大/缩小、"
            "确定性/可能性转换。"
            '只输出 JSON:{"issues":[{"type":"...","detail":"...","severity":"high|medium|low"}]}'
            "没有问题则输出 {\"issues\":[]}"
        )
        user = f"【润色前】\n{original}\n\n【润色后】\n{polished}"

        from tech_article_translator.translation.response_parser import parse_json_payload

        try:
            raw = await self.provider.check_translation(system, user)
            payload = parse_json_payload(raw)
            return payload.get("issues", [])
        except Exception:
            return [{"type": "check_failed", "detail": "语义检查调用失败", "severity": "low"}]
