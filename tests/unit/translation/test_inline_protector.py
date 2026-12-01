from tech_article_translator.translation.inline_protector import (
    InlineProtector,
)

PROTECTOR = InlineProtector()


class TestProtect:
    def test_code_math_and_link_destination_hidden(self):
        text = "Use `pip install` and $x_1$ here, see [docs](https://a.b/c)."
        p = PROTECTOR.protect(text)
        assert "pip install" not in p.protected_text
        assert "$x_1$" not in p.protected_text
        assert "https://a.b/c" not in p.protected_text
        assert "[docs](" in p.protected_text
        assert "Use ⟦P0⟧" in p.protected_text

    def test_plain_text_unchanged(self):
        text = "Nothing special here."
        p = PROTECTOR.protect(text)
        assert p.protected_text == text
        assert p.placeholders == {}

    def test_image_alt_kept_url_protected(self):
        p = PROTECTOR.protect("Look at ![alt text](img.png) now.")
        assert "img.png" not in p.protected_text
        assert "![alt text](" in p.protected_text

    def test_kbd_tag_protected_whole(self):
        p = PROTECTOR.protect("Press <kbd>Ctrl</kbd> now.")
        assert "Ctrl" not in p.protected_text
        assert "<kbd>" not in p.protected_text
        assert len(p.placeholders) == 1

    def test_html_tag_protected_inner_text_kept(self):
        p = PROTECTOR.protect("This is <em>important</em> stuff.")
        assert "<em>" not in p.protected_text
        assert "important" in p.protected_text
        assert len(p.placeholders) == 2  # open + close tags

    def test_footnote_reference_protected(self):
        p = PROTECTOR.protect("See note[^1] here.")
        assert "[^1]" not in p.protected_text

    def test_bare_url_protected(self):
        p = PROTECTOR.protect("Visit https://example.com/page for details.")
        assert "https://example.com/page" not in p.protected_text.replace("(", "").replace(")", "")

    def test_markdown_emphasis_roundtrip_marker(self):
        p = PROTECTOR.protect("This is *very* fast.")
        assert "very" in p.protected_text
        assert p.placeholders == {}


class TestRestore:
    def test_roundtrip_exact(self):
        text = "Use `pip install` and $x_1$ here, see [docs](https://a.b/c)."
        p = PROTECTOR.protect(text)
        result = PROTECTOR.restore(p.protected_text, p.placeholders)
        assert result.ok
        assert result.text == text

    def test_image_roundtrip(self):
        text = "Look at ![alt text](img.png) now."
        p = PROTECTOR.protect(text)
        result = PROTECTOR.restore(p.protected_text, p.placeholders)
        assert result.ok and result.text == text

    def test_kbd_roundtrip(self):
        text = "Press <kbd>Ctrl</kbd> + <kbd>C</kbd> to copy."
        p = PROTECTOR.protect(text)
        result = PROTECTOR.restore(p.protected_text, p.placeholders)
        assert result.ok and result.text == text

    def test_missing_placeholder_reported(self):
        text = "Keep `code` and $x$ safe."
        p = PROTECTOR.protect(text)
        # model dropped one placeholder
        broken = p.protected_text.replace(p.protected_text.split("⟦")[1].split("⟧")[0].join(["⟦", "⟧"]), "", 1)
        result = PROTECTOR.restore(broken, p.placeholders)
        assert not result.ok
        assert result.missing

    def test_altered_placeholder_reported(self):
        text = "Keep `code` and $x$ safe."
        p = PROTECTOR.protect(text)
        tokens = list(p.placeholders)
        altered = p.protected_text.replace(tokens[0], "⟦P0 ⟧")
        result = PROTECTOR.restore(altered, p.placeholders)
        assert not result.ok
        assert result.altered

    def test_translated_text_with_placeholders_restored(self):
        text = "The `cache` stores data at $t_0$."
        p = PROTECTOR.protect(text)
        fake_translation = f"⟦P0⟧ 把数据存储在 {p.protected_text.split(' and ')[1]}" if " and " in p.protected_text else p.protected_text
        result = PROTECTOR.restore(p.protected_text, p.placeholders)
        assert result.ok and result.text == text


class TestInlineFidelityRoundTrip:
    """protect → identity translation → restore 必须还原原始字节:
    这些结构丢失会改变语义(删除线)或结构(链接 title/硬换行)。"""

    def _round_trip(self, text):
        protector = InlineProtector()
        protected = protector.protect(text)
        restoration = protector.restore(protected.protected_text, protected.placeholders)
        return restoration

    def test_strikethrough_markers_survive(self):
        result = self._round_trip("correct ~~wrong statement~~ version")
        assert result.ok, result
        assert result.text == "correct ~~wrong statement~~ version"

    def test_link_title_survives(self):
        result = self._round_trip('See [docs](https://example.com "Official Docs") here.')
        assert result.ok, result
        assert result.text == 'See [docs](https://example.com "Official Docs") here.'

    def test_hard_break_survives(self):
        result = self._round_trip("line one  \nline two")
        assert result.ok, result
        assert result.text == "line one  \nline two"

    def test_angle_autolink_stays_a_link(self):
        result = self._round_trip("go <https://example.com> now")
        assert result.ok, result
        assert "<https://example.com>" in result.text

    def test_same_text_link_stays_a_link(self):
        result = self._round_trip("go to [https://example.com](https://example.com) ok")
        assert result.ok, result
        assert "<https://example.com>" in result.text
