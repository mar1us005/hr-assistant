import pytest

from hrapp import ai


@pytest.fixture
def openrouter(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    calls = []

    def fake_post(url, body, headers):
        calls.append((url, body, headers))
        return {"choices": [{"message": {"content": FAKE_ANSWER}}]}

    monkeypatch.setattr(ai, "_post", fake_post)
    return calls


FAKE_ANSWER = """Iată evaluarea:
```json
{"score": 81, "summary": "Potrivit.", "strengths": ["CRM: HubSpot"], "gaps": ["Engleză neclară"], "questions": ["Q1", "Q2", "Q3"]}
```"""


def test_openrouter_is_used_with_the_free_router(openrouter):
    assert ai.provider() == ("openrouter", "openrouter/free")
    result = ai.evaluate("Operator", ["CRM"], "CV")
    url, body, headers = openrouter[0]
    assert url.startswith("https://openrouter.ai/api/v1/") and body["model"] == "openrouter/free"
    assert headers["authorization"] == "Bearer test-key"
    assert result.score == 81 and result.mode == "OpenRouter (openrouter/free)" and result.gaps == ["Engleză neclară"]


def test_if_the_ai_fails_the_rules_take_over(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    def broken(*_):
        raise TimeoutError

    monkeypatch.setattr(ai, "_post", broken)
    result = ai.evaluate("Operator", ["Lucru cu CRM"], "Am lucrat cu CRM doi ani")
    assert result.mode == "Reguli, fără AI" and result.warnings and result.score == 100


@pytest.mark.parametrize("text", ['{"a": 1}', 'Sigur! {"a": 1} Spor.', '```json\n{"a": 1}\n```', '<think>{"b": 2}</think>{"a": 1}'])
def test_json_is_found_in_any_answer(text):
    assert ai.parse_json(text) == {"a": 1}


def test_no_key_means_rules(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert ai.provider() is None and ai.status() == "oprit, merge pe reguli"
