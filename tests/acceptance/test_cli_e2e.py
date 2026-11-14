"""CLI end-to-end acceptance (mock provider; spec Phase 1 + 19.1)."""

import json
import re

from tech_article_translator.main import main


def test_cli_translate_mock_end_to_end(sample_article_path, tmp_path, capsys):
    out_dir = tmp_path / "export"
    code = main(
        [
            "translate",
            str(sample_article_path),
            "-o",
            str(out_dir),
            "--mock",
        ]
    )
    assert code == 0
    md_path = out_dir / "article.zh-CN.md"
    report_path = out_dir / "translation-report.json"
    assert md_path.exists() and report_path.exists()

    output = md_path.read_text(encoding="utf-8")
    # 19.1 acceptance: protected structures intact
    assert "System.out.println" in output
    assert "graph TD" in output
    assert "E = mc^2" in output
    assert "images/cpu-arch.png" in output
    assert "https://example.com/assets/diagram.png" in output
    assert "https://example.com/paper" in output
    assert "[^1]:" in output
    assert 'title: "How CPU Cache Works"' in output
    assert "【MOCK】" in output

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["integrity"] == "ok"
    assert report["totals"]["failed"] == 0
    assert report["totals"]["completed"] == report["totals"]["translatable"]

    stdout = capsys.readouterr().out
    assert "导出" in stdout


def test_cli_inspect_tree(sample_article_path, capsys):
    code = main(["inspect", str(sample_article_path), "--tree"])
    assert code == 0
    stdout = capsys.readouterr().out
    assert "n0001" in stdout
    assert "code_block" in stdout


def test_cli_missing_input_fails_cleanly(tmp_path, capsys):
    code = main(["translate", str(tmp_path / "nope.md"), "--mock", "-o", str(tmp_path)])
    assert code != 0
    stderr = capsys.readouterr().err
    assert "nope.md" in stderr or "不存在" in stderr or "not found" in stderr.lower()


def _generate_long_article(chapters: int = 40, paragraphs: int = 10, words: int = 75):
    parts = []
    for c in range(chapters):
        parts.append(f"# Chapter {c}: The Cache System Part {c}\n")
        for p in range(paragraphs):
            body = " ".join(f"cache{c}{j}" for j in range(words))
            parts.append(
                f"Paragraph {c}-{p}. The memory subsystem delivers {body} "
                "to the processor pipeline efficiently.\n"
            )
        if c % 5 == 0:
            parts.append("```python\nvalue = computation(c)\n```\n")
    text = "\n".join(parts)
    word_count = len(re.findall(r"[A-Za-z0-9]+", text))
    return text, word_count


def test_cli_long_article_30k_words(tmp_path):
    text, word_count = _generate_long_article()
    assert word_count >= 30000
    input_path = tmp_path / "long.md"
    input_path.write_text(text, encoding="utf-8")
    out_dir = tmp_path / "long-out"

    from tech_article_translator.main import main as cli_main

    code = cli_main(["translate", str(input_path), "-o", str(out_dir), "--mock"])
    assert code == 0

    output = (out_dir / "article.zh-CN.md").read_text(encoding="utf-8")
    report = json.loads((out_dir / "translation-report.json").read_text(encoding="utf-8"))
    assert report["integrity"] == "ok"
    assert report["totals"]["failed"] == 0
    # content neither dropped nor duplicated: same heading count as input
    assert output.count("\n# ") == text.count("\n# ")
    # code blocks survived
    assert output.count("```python") == text.count("```python")
