from tech_article_translator.providers.tokens import TokenEstimator
from tech_article_translator.translation.sentence_splitter import SentenceSplitter

SPLITTER = SentenceSplitter()
ESTIMATOR = TokenEstimator()


def test_short_text_single_part():
    text = "Only one sentence here."
    assert SPLITTER.split(text, 100, ESTIMATOR) == [text]


def test_join_identity_with_separators():
    text = "First sentence. Second sentence! Third one? Trailing tail"
    parts = SPLITTER.split(text, 4, ESTIMATOR)
    assert "".join(parts) == text
    assert len(parts) >= 3


def test_sentence_count_matches():
    text = "Aaa bbb ccc ddd. Eee fff ggg hhh! Iii jjj kkk."
    parts = SentenceSplitter().split(text, 5, ESTIMATOR)
    assert len(parts) == 3
    assert [p.lstrip()[:3] for p in parts] == ["Aaa", "Eee", "Iii"]


def test_decimal_point_not_sentence_end():
    text = "The value is 3.14 exactly here. Next sentence follows."
    parts = SPLITTER.split(text, 12, ESTIMATOR)
    assert len(parts) == 2
    assert parts[0].startswith("The value is 3.14")


def test_giant_sentence_bisected_on_words_without_loss():
    words = ["word%03d" % i for i in range(200)]  # no punctuation at all
    text = " ".join(words)
    parts = SPLITTER.split(text, 20, ESTIMATOR)
    assert len(parts) > 1
    assert "".join(parts) == text
    for part in parts:
        assert ESTIMATOR.estimate(part) <= 20 + 8  # small packing tolerance


def test_mixed_sentences_and_giant():
    text = "Short one. " + " ".join(["w%d" % i for i in range(100)]) + " End here."
    parts = SPLITTER.split(text, 15, ESTIMATOR)
    assert "".join(parts) == text
    assert all(ESTIMATOR.estimate(p) <= 15 + 8 for p in parts)
