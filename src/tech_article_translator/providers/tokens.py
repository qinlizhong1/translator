"""Conservative token estimation.

No reliable universal counting API exists across providers, so we estimate:
non-ASCII (mostly CJK) counts one token per character, ASCII counts one
token per four characters. Chunk budgets keep 25% headroom on top.
"""


class TokenEstimator:
    def estimate(self, text: str) -> int:
        non_ascii = sum(1 for char in text if ord(char) > 127)
        ascii_count = len(text) - non_ascii
        return non_ascii + ascii_count // 4
