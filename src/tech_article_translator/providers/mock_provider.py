"""Deterministic mock provider for tests and `--mock` pipeline runs.

Every translation is prefixed with 【MOCK】 so mock output can never be
mistaken for real model output. Placeholders survive untouched.
"""

import json
import re

from tech_article_translator.core.config import ProviderConfig
from tech_article_translator.providers.base import BaseLLMProvider

_WORD_MAP = {
    "the": "该",
    "cache": "缓存",
    "line": "行",
    "memory": "内存",
    "unit": "单位",
    "fast": "快速",
    "is": "是",
    "are": "是",
    "and": "和",
}

_SEGMENT_LIST_RE = re.compile(r"\[\s*\{.*}\s*]", re.DOTALL)


class MockProvider(BaseLLMProvider):
    name = "mock"

    def __init__(self, config: ProviderConfig | None = None) -> None:
        super().__init__(config or ProviderConfig(name="mock", model="mock"))

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> str:
        if "润色" in system or "polish" in system.lower():
            marker = "【待润色段落】\n"
            idx = user.find(marker)
            if idx >= 0:
                text = user[idx + len(marker):]
                end = text.find("\n请直接输出")
                if end > 0:
                    text = text[:end].strip()
                return text.lstrip("# ").strip()
            return user
        if "翻译" in system or "translation" in system.lower():
            return self._translate(user)
        if "汇总" in system:
            return json.dumps(
                {
                    "article_title": "Mock Long Article",
                    "domain": "Computer Architecture",
                    "summary": "【MOCK】全局摘要：关于缓存体系结构的长文。",
                    "translation_style": "professional",
                    "chapters": [],
                    "terminology": [
                        {"source": "Cache Line", "target": "缓存行", "description": "【MOCK】"}
                    ],
                },
                ensure_ascii=False,
            )
        if "分析" in system:
            return self._analysis(user)
        if "审校" in system or "质量" in system:
            return json.dumps({"issues": []}, ensure_ascii=False)
        return "【MOCK】摘要：前文讨论了缓存与内存层次结构。"

    async def translate(self, system: str, user: str) -> str:
        return self._translate(user)

    async def analyze_article(self, system: str, user: str) -> str:
        return self._analysis(user)

    async def summarize_context(self, system: str, user: str) -> str:
        return "【MOCK】摘要：前文介绍了缓存体系结构与缓存行的概念。"

    async def check_translation(self, system: str, user: str) -> str:
        return json.dumps({"issues": []}, ensure_ascii=False)

    @staticmethod
    def _translate(user: str) -> str:
        match = _SEGMENT_LIST_RE.search(user)
        translations = []
        if match:
            try:
                segments = json.loads(match.group(0))
            except json.JSONDecodeError:
                segments = []
            for segment in segments:
                segment_id = segment.get("segment_id", "")
                translations.append(
                    {
                        "segment_id": segment_id,
                        "translated_text": "【MOCK】" + MockProvider._fake(segment.get("text", "")),
                    }
                )
        chunk_id_match = re.search(r"【chunk_id】(\S+)", user)
        return json.dumps(
            {
                "chunk_id": chunk_id_match.group(1) if chunk_id_match else "",
                "translations": translations,
                "issues": [],
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _analysis(user: str) -> str:
        title_match = re.search(r"【章节标题】(.*)", user)
        title = title_match.group(1).strip() if title_match else "Mock Article"
        return json.dumps(
            {
                "article_title": title,
                "domain": "Computer Architecture",
                "summary": "【MOCK】关于缓存体系结构的技术文章。",
                "translation_style": "professional",
                "chapters": [
                    {"chapter_id": "ch001", "title": title, "summary": "【MOCK】章节摘要。"}
                ],
                "terminology": [
                    {
                        "source": "Cache Line",
                        "target": "缓存行",
                        "description": "【MOCK】缓存与内存之间传输数据的单位。",
                    }
                ],
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _fake(text: str) -> str:
        def replace_word(match: re.Match) -> str:
            word = match.group(0)
            return _WORD_MAP.get(word.lower(), word)

        return re.sub(r"[A-Za-z]+", replace_word, text)
