"""Inline element protection: swap sensitive inline fragments for ⟦Pn⟧ placeholders.

The model only ever sees placeholder-marked text; URLs, code spans, math and
HTML tags never reach it. Restoration verifies every placeholder survived.
"""

import re

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.footnote import footnote_plugin
from pydantic import BaseModel

_FULL_PROTECT_TAGS = {"kbd", "code", "samp", "var"}
_TAG_NAME_RE = re.compile(r"^</?\s*([a-zA-Z][a-zA-Z0-9-]*)")
_PLACEHOLDER_SCAN = re.compile(r"⟦[^⟧]*⟧")

_EMPHASIS_MARKERS = {
    "em_open": "*",
    "em_close": "*",
    "strong_open": "**",
    "strong_close": "**",
    # markdown-it 的删除线是 s_open/s_close(<s> 元素);写成 del_* 永不命中,
    # ~~删除内容~~ 的标记会被静默丢掉,语义反转
    "s_open": "~~",
    "s_close": "~~",
}

_SELF_CONTAINED = {"code_inline", "math_inline", "math_block", "footnote_ref", "autolink"}

_FOOTNOTE_REF_SCAN = re.compile(r"\[\^([^\]\s]+)\]")


class ProtectedInline(BaseModel):
    protected_text: str
    placeholders: dict[str, str]


class RestorationResult(BaseModel):
    text: str
    missing: list[str]
    altered: list[str]
    ok: bool


class InlineProtector:
    def __init__(self) -> None:
        self._md = (
            MarkdownIt("gfm-like").use(footnote_plugin).use(dollarmath_plugin)
        )

    def protect(self, text: str) -> ProtectedInline:
        parsed = self._md.parseInline(text, env=self._prepare_env(text)) or []
        if parsed and parsed[0].type == "inline":
            tokens = parsed[0].children or []
        else:
            tokens = []
        placeholders: dict[str, str] = {}
        counter = [0]

        def add_placeholder(value: str) -> str:
            token = f"⟦P{counter[0]}⟧"
            counter[0] += 1
            placeholders[token] = value
            return token

        rendered = self._render(tokens, 0, len(tokens), add_placeholder)
        return ProtectedInline(protected_text=rendered, placeholders=placeholders)

    def restore(self, translated: str, placeholders: dict[str, str]) -> RestorationResult:
        text = translated
        missing: list[str] = []
        for token, original in placeholders.items():
            if token in text:
                text = text.replace(token, original)
            else:
                missing.append(token)
        altered = _PLACEHOLDER_SCAN.findall(text)
        return RestorationResult(
            text=text,
            missing=missing,
            altered=altered,
            ok=not missing and not altered,
        )

    def _render(self, tokens: list[Token], lo: int, hi: int, add_ph) -> str:
        out: list[str] = []
        i = lo
        while i < hi:
            token = tokens[i]
            kind = token.type
            if kind == "text":
                out.append(token.content)
            elif kind == "image":
                alt = token.content
                src = token.attrs.get("src", "")
                out.append(f"![{alt}]({add_ph(src)})")
            elif kind in _SELF_CONTAINED:
                out.append(add_ph(self._raw_of(token)))
            elif kind == "html_inline":
                i = self._render_html_inline(tokens, i, out, add_ph)
            elif kind == "link_open":
                close = self._find_close(tokens, i, "link_close")
                href = token.attrs.get("href", "")
                title = token.attrs.get("title") or ""
                inner = self._render(tokens, i + 1, close, add_ph)
                if inner.strip() == href:
                    # 两种来源都会归一到这里:尖角自动链接与 [url](url)。
                    # 用尖角形式还原,CommonMark 才能继续解析为链接
                    out.append(add_ph(f"<{href}>"))
                else:
                    destination = href + (f' "{title}"' if title else "")
                    out.append(f"[{inner}]({add_ph(destination)})")
                i = close
            elif kind in _EMPHASIS_MARKERS:
                out.append(_EMPHASIS_MARKERS[kind])
            elif kind in ("softbreak", "hardbreak"):
                # 硬换行(行尾双空格/反斜杠)在 token 里已丢掉原始形态,
                # 用规范形式 "  \n" 还原,保持换行语义不丢
                out.append("  \n" if kind == "hardbreak" else "\n")
            elif kind == "footnote_block_open":
                pass
            i += 1
        return "".join(out)

    def _render_html_inline(self, tokens: list[Token], i: int, out: list[str], add_ph) -> int:
        token = tokens[i]
        match = _TAG_NAME_RE.match(token.content or "")
        name = match.group(1).lower() if match else ""
        is_closing = (token.content or "").startswith("</")

        if name in _FULL_PROTECT_TAGS and not is_closing:
            chunk = [token.content]
            j = i + 1
            while j < len(tokens):
                candidate = tokens[j]
                if candidate.type == "html_inline":
                    candidate_match = _TAG_NAME_RE.match(candidate.content or "")
                    candidate_name = candidate_match.group(1).lower() if candidate_match else ""
                    if candidate_name == name:
                        chunk.append(candidate.content)
                        break
                    chunk.append(candidate.content)
                elif candidate.type == "text":
                    chunk.append(candidate.content)
                else:
                    chunk.append(candidate.content or "")
                j += 1
            out.append(add_ph("".join(chunk)))
            return j

        out.append(add_ph(token.content))
        return i

    def _find_close(self, tokens: list[Token], open_index: int, close_type: str) -> int:
        for j in range(open_index + 1, len(tokens)):
            if tokens[j].type == close_type:
                return j
        return len(tokens) - 1

    def _prepare_env(self, text: str) -> dict:
        labels = sorted(set(_FOOTNOTE_REF_SCAN.findall(text)))
        if not labels:
            return {}
        return {
            "footnotes": {
                "refs": {f":{label}": index for index, label in enumerate(labels)},
                "list": {
                    index: {"label": label, "count": 0}
                    for index, label in enumerate(labels)
                },
            }
        }

    @staticmethod
    def _raw_of(token: Token) -> str:
        if token.type == "code_inline":
            delim = token.markup or "`"
            return f"{delim}{token.content}{delim}"
        if token.type == "math_inline":
            delim = token.markup or "$"
            return f"{delim}{token.content}{delim}"
        if token.type == "autolink":
            return f"<{token.content}>"
        if token.type == "footnote_ref":
            return f"[^{token.meta.get('label', '')}]"
        return token.content
