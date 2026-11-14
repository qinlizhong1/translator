from tech_article_translator.providers.tokens import TokenEstimator


def test_empty_string_is_zero():
    assert TokenEstimator().estimate("") == 0


def test_pure_ascii_quarter_ratio():
    assert TokenEstimator().estimate("a" * 400) == 100
    assert TokenEstimator().estimate("a" * 401) == 100
    assert TokenEstimator().estimate("a" * 404) == 101


def test_pure_cjk_one_token_per_char():
    assert TokenEstimator().estimate("缓存" * 50) == 100


def test_mixed_formula_exact():
    text = "abc缓存def行"  # 6 ascii + 3 cjk
    assert TokenEstimator().estimate(text) == 3 + 6 // 4  # 3 + 1 = 4


def test_newlines_are_ascii():
    assert TokenEstimator().estimate("\n" * 8) == 2
