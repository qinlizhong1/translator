"""Polishing prompt system tests."""

import pytest

from tech_article_translator.models import TerminologyEntry
from tech_article_translator.polishing.polishing_prompt import (
    POLISHING_RULES,
    POLISH_LEVELS,
    PolishContext,
    PolishingPromptManager,
)


class TestRules:
    def test_contains_core_principles(self):
        assert "保持原意" in POLISHING_RULES
        assert "技术准确性" in POLISHING_RULES
        assert "第一优先级" in POLISHING_RULES
        assert "第二优先级" in POLISHING_RULES
        assert "第三优先级" in POLISHING_RULES
        assert "禁止" in POLISHING_RULES

    def test_levels_exist(self):
        assert set(POLISH_LEVELS) >= {"light", "standard", "deep"}


class TestPromptBuild:
    def make_context(self, **overrides):
        defaults = dict(
            article_summary="关于 CPU 缓存的技术文章",
            chapter_title="Cache Lines",
            chapter_summary="介绍缓存行的概念",
            prev_chapter_tail="上一章介绍了缓存层次",
            prev_paragraph_original="缓存行通常为 64 字节。",
            prev_paragraph_polished="每一行缓存的大小通常为 64 字节。",
            next_paragraph_original="缓存命中的延迟很低。",
            terminology=[TerminologyEntry(id="t", source_term="Cache", target_term="缓存")],
            style="professional",
        )
        defaults.update(overrides)
        return PolishContext(**defaults)

    def test_system_contains_rules(self):
        manager = PolishingPromptManager()
        system, user = manager.build_polish_prompt("待润色文本", self.make_context(), "standard")
        assert POLISHING_RULES in system

    def test_level_changes_prompt(self):
        manager = PolishingPromptManager()
        _, user_light = manager.build_polish_prompt("文本", self.make_context(), "light")
        _, user_deep = manager.build_polish_prompt("文本", self.make_context(), "deep")
        assert user_light != user_deep

    def test_context_fields_in_user_prompt(self):
        manager = PolishingPromptManager()
        _, user = manager.build_polish_prompt("待润色", self.make_context(), "standard")
        assert "CPU 缓存" in user  # article_summary
        assert "Cache Lines" in user  # chapter_title
        assert "缓存" in user  # terminology target
        assert "待润色" in user  # the text to polish

    def test_prev_paragraph_polished_included(self):
        manager = PolishingPromptManager()
        _, user = manager.build_polish_prompt("文本", self.make_context(), "standard")
        assert "64 字节" in user  # from prev_paragraph_polished

    def test_next_paragraph_included(self):
        manager = PolishingPromptManager()
        _, user = manager.build_polish_prompt("文本", self.make_context(), "standard")
        assert "缓存命中" in user  # from next_paragraph_original
