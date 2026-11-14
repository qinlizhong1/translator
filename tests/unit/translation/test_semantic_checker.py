import json

import pytest

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.models import TerminologyEntry
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.translation.semantic_checker import (
    SemanticChecker,
    SemanticIssue,
)


class FakeProvider(BaseLLMProvider):
    name = "fake"

    def __init__(self, responses):
        super().__init__(ProviderConfig(name="fake", model="fake"))
        self.responses = list(responses)
        self.calls = []

    async def complete(self, system, user, *, json_mode=True):
        self.calls.append(user)
        return self.responses.pop(0)

    async def translate(self, system, user):
        return ""

    async def analyze_article(self, system, user):
        return ""

    async def summarize_context(self, system, user):
        return ""

    async def check_translation(self, system, user):
        return await self.complete(system, user)


ISSUES_PAYLOAD = {
    "issues": [
        {
            "node_id": "n0002",
            "type": "term_inconsistent",
            "source": "The cache line is fast.",
            "current": "缓存线很快。",
            "suggestion": "缓存行很快。",
            "severity": "medium",
        }
    ]
}


def make_docs():
    original = MarkdownParser().parse(
        "# T\n\nThe cache line is fast.\n\nThe cache line is safe.\n"
    )
    translated = MarkdownParser().parse(
        "# T\n\n缓存线很快。\n\n缓存线很安全。\n"
    )
    for node in translated.nodes:
        if node.is_translatable:
            node.translated_content = node.raw
    return original, translated


async def test_parses_structured_issues():
    provider = FakeProvider([json.dumps(ISSUES_PAYLOAD, ensure_ascii=False)])
    original, translated = make_docs()
    checker = SemanticChecker(provider=provider, batch_size=6)
    issues = await checker.check(
        original, translated, [TerminologyEntry(id="t", source_term="Cache Line", target_term="缓存行")]
    )
    assert len(issues) == 1
    issue = issues[0]
    assert isinstance(issue, SemanticIssue)
    assert issue.node_id == "n0002"
    assert issue.severity == "medium"
    assert issue.suggestion == "缓存行很快。"


async def test_multiple_batches_call_provider_repeatedly():
    payload = json.dumps(ISSUES_PAYLOAD, ensure_ascii=False)
    provider = FakeProvider([payload, payload, payload])
    original = MarkdownParser().parse(
        "# T\n\n" + "\n\n".join(f"Paragraph {i} about caches." for i in range(14)) + "\n"
    )
    translated = MarkdownParser().parse(
        "# T\n\n" + "\n\n".join(f"第 {i} 段,关于缓存。" for i in range(14)) + "\n"
    )
    for node in translated.nodes:
        if node.is_translatable:
            node.translated_content = node.raw
    checker = SemanticChecker(provider=provider, batch_size=6)
    issues = await checker.check(original, translated, [])
    assert len(provider.calls) == 3
    assert len(issues) == 3


async def test_broken_json_records_check_failed_not_crash():
    provider = FakeProvider(["### not json ###"])
    original, translated = make_docs()
    checker = SemanticChecker(provider=provider)
    issues = await checker.check(original, translated, [])
    assert issues and issues[0].type == "check_failed"
    assert issues[0].severity == "low"


async def test_checker_has_no_writeback_api():
    methods = {name for name in dir(SemanticChecker) if not name.startswith("__")}
    forbidden = {"apply", "apply_suggestion", "write", "fix", "overwrite", "set_translation"}
    assert not (methods & forbidden)
    import inspect

    for name in methods:
        signature = inspect.signature(getattr(SemanticChecker, name))
        assert "new_translation" not in signature.parameters
