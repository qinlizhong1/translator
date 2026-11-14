"""Conservative sentence-boundary splitting for overlong paragraphs.

Parts concatenate back to the original text byte-for-byte (separators stay
attached to the preceding part). A sentence longer than the budget is
bisected on word boundaries. Decimal points followed by digits do not
count as sentence ends.
"""

import re

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])")
_WORD_TOKEN = re.compile(r"\s*\S+")


class SentenceSplitter:
    def split(self, text: str, max_tokens: int, estimator) -> list[str]:
        if estimator.estimate(text) <= max_tokens:
            return [text]

        sentences = self._split_sentences(text)
        if len(sentences) <= 1:
            return self._bisect_words(text, max_tokens, estimator)

        parts: list[str] = []
        current = ""
        for sentence in sentences:
            if estimator.estimate(sentence) > max_tokens:
                if current:
                    parts.append(current)
                    current = ""
                parts.extend(self._bisect_words(sentence, max_tokens, estimator))
                continue
            candidate = current + sentence
            if current and estimator.estimate(candidate) > max_tokens:
                parts.append(current)
                current = sentence
            else:
                current = candidate
        if current:
            parts.append(current)
        return parts

    @staticmethod
    def _split_sentences(text: str) -> list[str]:
        starts = [0]
        for match in _SENTENCE_BOUNDARY.finditer(text):
            starts.append(match.end())
        starts.append(len(text))
        return [text[a:b] for a, b in zip(starts, starts[1:]) if b > a]

    @staticmethod
    def _bisect_words(text: str, max_tokens: int, estimator) -> list[str]:
        tokens = _WORD_TOKEN.findall(text)
        consumed = "".join(tokens)
        if consumed != text:
            tokens.append(text[len(consumed):])
        groups: list[str] = []
        current = ""
        for token in tokens:
            candidate = current + token
            if current and estimator.estimate(candidate) > max_tokens:
                groups.append(current)
                current = token
            else:
                current = candidate
        if current:
            groups.append(current)
        return groups or [text]
