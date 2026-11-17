"""SemanticGuard L1: deterministic technical accuracy protection."""

import pytest

from tech_article_translator.models import TerminologyEntry
from tech_article_translator.polishing.semantic_guard import (
    GuardResult,
    GuardViolation,
    SemanticGuardL1,
)


GUARD = SemanticGuardL1()


def term(source, target):
    return TerminologyEntry(id=f"t-{source}", source_term=source, target_term=target)


class TestPasses:
    def test_identical_text_passes(self):
        result = GUARD.check("CPU 缓存行通常为 64 字节。", "CPU 缓存行通常为 64 字节。", [])
        assert result.passed
        assert result.violations == []

    def test_word_order_change_numbers_preserved(self):
        original = "缓存行为 64 字节,延迟为 4 纳秒。"
        polished = "每一行缓存的大小是 64 字节,延迟为 4 纳秒。"
        result = GUARD.check(original, polished, [])
        assert result.passed

    def test_negation_preserved(self):
        original = "CPU 不会直接访问内存。"
        polished = "CPU 并不会直接去访问内存。"
        result = GUARD.check(original, polished, [])
        assert result.passed

    def test_condition_preserved(self):
        original = "仅当缓存命中时才返回数据。"
        polished = "只有缓存命中时才会返回数据。"
        result = GUARD.check(original, polished, [])
        assert result.passed


class TestNumbers:
    def test_number_changed_rejected(self):
        original = "缓存行大小为 64 字节。"
        polished = "缓存行大小为 128 字节。"
        result = GUARD.check(original, polished, [])
        assert not result.passed
        assert any(v.check == "numbers" for v in result.violations)

    def test_version_number_changed_rejected(self):
        result = GUARD.check("使用 v2.3 版本。", "使用 v3.2 版本。", [])
        assert not result.passed

    def test_percentage_changed_rejected(self):
        result = GUARD.check("命中率为 90%。", "命中率为 95%。", [])
        assert not result.passed

    def test_small_integer_drop_demoted_to_warning(self):
        # 记号密集文章(h1/第 1 层)重写时合并引用是正常润色:
        # 裸小整数(无单位/小数/≥3位)计数下降只警告,不再硬拒
        result = GUARD.check("需要 3 个节点。", "需要若干个节点。", [])
        assert result.passed
        assert any(v.check == "numbers_soft" for v in result.warnings)

    def test_notation_merge_passes(self):
        original = "第 1 层与第 2 层的输出,送入第 2 层继续计算。"
        polished = "前一层的输出送入后一层继续计算。"
        result = GUARD.check(original, polished, [])
        assert result.passed

    def test_new_small_integer_still_rejected(self):
        result = GUARD.check("隐藏层负责特征提取。", "第 7 个隐藏层负责特征提取。", [])
        assert not result.passed
        assert any(v.check == "numbers" for v in result.violations)


class TestNegation:
    def test_negation_removed_rejected(self):
        original = "这种方法不会导致数据丢失。"
        polished = "这种方法会导致数据丢失。"
        result = GUARD.check(original, polished, [])
        assert result.passed  # non-blocking
        assert any(v.check == "negation" for v in result.warnings)

    def test_negation_added_warned(self):
        original = "缓存可以提高性能。"
        polished = "缓存不可以提高性能。"
        result = GUARD.check(original, polished, [])
        assert result.passed  # warning
        assert result.warnings


class TestConditions:
    def test_condition_removed_warned(self):
        original = "仅当配置正确时才能启动。"
        polished = "配置正确时就能启动。"
        result = GUARD.check(original, polished, [])
        assert result.passed
        assert result.warnings


class TestQuantifiers:
    def test_universal_to_partial_rejected(self):
        original = "所有 CPU 都有 L1 缓存。"
        polished = "部分 CPU 有 L1 缓存。"
        result = GUARD.check(original, polished, [])
        assert result.passed  # non-blocking
        assert any(v.check == "quantifiers" for v in result.warnings)

    def test_certainty_to_possibility_warned(self):
        original = "这种方法总是有效。"
        polished = "这种方法有时有效。"
        result = GUARD.check(original, polished, [])
        assert result.passed  # warning, not blocking
        assert result.warnings


class TestTerminology:
    def test_term_dropped_flagged(self):
        original = "缓存行是基本传输单位。"
        polished = "cache line 是基本传输单位。"
        result = GUARD.check(original, polished, [term("Cache Line", "缓存行")])
        warnings = [v for v in result.warnings if v.check == "terminology"]
        assert len(warnings) >= 1

    def test_terms_preserved_passes(self):
        original = "缓存行是传输单位,缓存命中时延迟很低。"
        polished = "每一行缓存作为传输的基本单位,当命中缓存时延迟极低。"
        result = GUARD.check(
            original, polished,
            [term("Cache Line", "缓存行"), term("Cache Hit", "缓存命中")],
        )
        assert result.passed


class TestUnits:
    def test_unit_changed_rejected(self):
        result = GUARD.check("延迟为 4 ms。", "延迟为 4 s。", [])
        assert not result.passed
        assert any(v.check == "units" for v in result.violations)

    def test_standalone_english_a_not_counted_as_unit(self):
        # 单位字母必须紧跟数字才算;"a" 作冠词不得按安培计数
        result = GUARD.check(
            "this is a cache of a neural network", "this is a neural network cache", []
        )
        assert result.passed


class TestEdgeCases:
    def test_empty_texts_pass(self):
        result = GUARD.check("", "", [])
        assert result.passed

    def test_placeholder_survival(self):
        original = "使用 ⟦P0⟧ 进行操作。"
        polished = "通过 ⟦P0⟧ 来执行操作。"
        result = GUARD.check(original, polished, [])
        assert result.passed
