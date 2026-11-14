from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def sample_article_path() -> Path:
    path = FIXTURES_DIR / "sample_article.md"
    if not path.exists():
        pytest.fail(f"fixture missing: {path}")
    return path


@pytest.fixture
def sample_article_text(sample_article_path: Path) -> str:
    return sample_article_path.read_text(encoding="utf-8")
