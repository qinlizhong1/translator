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


class TestFulltextPrompt:
    def make_context(self, **overrides):
        defaults = dict(
            article_summary="关于卷积神经网络的技术文章",
            terminology=[TerminologyEntry(id="t", source_term="CNN", target_term="卷积神经网络")],
        )
        defaults.update(overrides)
        return PolishContext(**defaults)

    def test_fulltext_prompt_contains_placeholder_and_merge_rules(self):
        from tech_article_translator.polishing.polishing_prompt import (
            FULLTEXT_POLISHING_RULES,
        )

        manager = PolishingPromptManager()
        system, user = manager.build_fulltext_prompt(
            "## 标题\n\n正文。", self.make_context(), "deep"
        )
        assert system is FULLTEXT_POLISHING_RULES
        assert "⟦" in system and "原样" in system and "原顺序" in system
        assert "合并" in system  # 明确授权合并/拆分段落
        assert "层级" in system  # 标题层级数量不变
        assert "⟦B" not in system and "⟦P" not in system  # 不教具体语法,防模型自造标记
        assert "严禁创建" in system  # 明令禁止新增标记

    def test_fulltext_prompt_keeps_level_and_terms(self):
        manager = PolishingPromptManager()
        _, user = manager.build_fulltext_prompt(
            "正文。", self.make_context(), "deep"
        )
        assert "卷积神经网络" in user  # 术语表
        assert "深度" in user  # POLISH_LEVELS["deep"] 文案

    def test_old_rules_untouched(self):
        """POLISHING_RULES 必须与 git HEAD 中的逐字一致(规格保护)。"""
        import re
        import subprocess
        from pathlib import Path

        import tech_article_translator.polishing.polishing_prompt as pm

        def constant_source(text: str, name: str) -> str:
            match = re.search(rf'{name} = """(.*?)"""', text, re.DOTALL)
            assert match, f"{name} not found"
            return match.group(1)

        repo_root = Path(pm.__file__).resolve().parents[3]
        head = subprocess.run(
            ["git", "show", "HEAD:src/tech_article_translator/polishing/polishing_prompt.py"],
            capture_output=True,
            text=True,
            cwd=repo_root,
        ).stdout
        current = Path(pm.__file__).read_text(encoding="utf-8")
        assert constant_source(current, "POLISHING_RULES") == constant_source(head, "POLISHING_RULES")


class TestFulltextPromptContext:
    def make_context(self, **overrides):
        defaults = dict(
            article_summary="摘要",
            prev_chapter_tail="上一章节润色后的结尾内容。",
        )
        defaults.update(overrides)
        return PolishContext(**defaults)

    def test_prev_chapter_tail_rendered(self):
        manager = PolishingPromptManager()
        _, user = manager.build_fulltext_prompt("正文。", self.make_context(), "deep")
        assert "上一章节润色后的结尾内容。" in user

    def test_no_tail_no_marker(self):
        manager = PolishingPromptManager()
        _, user = manager.build_fulltext_prompt(
            "正文。", self.make_context(prev_chapter_tail=""), "deep"
        )
        assert "上一章节结尾" not in user


class TestFulltextPromptEnrichment:
    def test_article_title_and_domain_rendered(self):
        manager = PolishingPromptManager()
        ctx = PolishContext(
            article_summary="摘要",
            article_title="理解卷积神经网络",
            domain="Deep Learning",
        )
        _, user = manager.build_fulltext_prompt("正文。", ctx, "deep")
        assert "理解卷积神经网络" in user
        assert "Deep Learning" in user

    def test_terminology_description_rendered(self):
        manager = PolishingPromptManager()
        ctx = PolishContext(
            terminology=[
                TerminologyEntry(
                    id="t", source_term="convolution", target_term="卷积",
                    description="一种数学运算,非卷积包装",
                )
            ]
        )
        _, user = manager.build_fulltext_prompt("正文。", ctx, "deep")
        assert "一种数学运算" in user


class TestSegmentPromptDescription:
    def test_polish_prompt_terms_carry_description(self):
        manager = PolishingPromptManager()
        ctx = PolishContext(
            terminology=[
                TerminologyEntry(
                    id="t", source_term="cache", target_term="缓存",
                    description="高速存储层",
                )
            ]
        )
        _, user = manager.build_polish_prompt("文本。", ctx, "standard")
        assert "高速存储层" in user
