import os

import pytest

os.environ.setdefault("HR_TODAY", "2026-12-14")
for key in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
    os.environ.pop(key, None)


@pytest.fixture
def conn():
    from hrapp import db, seed
    connection = db.connect(":memory:")
    seed.seed(connection)
    yield connection
    connection.close()
