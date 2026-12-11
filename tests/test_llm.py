from __future__ import annotations

import json

import httpx
import pytest

from editorial.agents.llm import (
    ChatResult,
    LLMError,
    ModelEmptyResponse,
    ModelTruncated,
    OpenAICompatibleClient,
    extract_json,
)


def response(status: int = 200, payload: dict | None = None, *, text: str | None = None, headers=None):
    body = text if text is not None else json.dumps(payload or {})
    return httpx.Response(
        status_code=status,
        content=body.encode(),
        headers=headers or {},
        request=httpx.Request("POST", "https://provider.test/v1/chat/completions"),
    )


def completion(content: str, finish: str = "stop", reasoning: str = "", reasoning_tokens: int = 0):
    payload = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content, "reasoning_content": reasoning},
                "finish_reason": finish,
            }
        ],
        "usage": {
            "prompt_tokens": 1200,
            "completion_tokens": 4000 if reasoning_tokens else 80,
            "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
        },
    }
    return response(200, payload)


@pytest.fixture
def client():
    return OpenAICompatibleClient(
        base_url="https://provider.test/v1",
        api_key="sk-test",
        default_model="reasoning-model",
        timeout=5,
    )


def test_reasoning_model_exhausting_budget_is_a_truncation_error(client, monkeypatch):
    monkeypatch.setattr(
        "editorial.agents.llm.httpx.post",
        lambda *a, **k: completion("", finish="length", reasoning="thinking…" * 500, reasoning_tokens=4000),
    )
    with pytest.raises(ModelTruncated) as excinfo:
        client.chat(system="s", user="u", max_tokens=4000)
    message = str(excinfo.value)
    assert "Max output tokens" in message
    assert "4000" in message
    assert excinfo.value.tokens_out == 4000


def test_cut_off_json_is_a_truncation_error(client, monkeypatch):
    monkeypatch.setattr(
        "editorial.agents.llm.httpx.post",
        lambda *a, **k: completion('{"edits": [{"paragraph_id": "p_1"', finish="length"),
    )
    with pytest.raises(ModelTruncated):
        client.chat(system="s", user="u", max_tokens=8000)


def test_empty_content_is_reported(client, monkeypatch):
    monkeypatch.setattr(
        "editorial.agents.llm.httpx.post",
        lambda *a, **k: completion("", finish="stop"),
    )
    with pytest.raises(ModelEmptyResponse):
        client.chat(system="s", user="u")


def test_reasoning_metadata_is_exposed(client, monkeypatch):
    monkeypatch.setattr(
        "editorial.agents.llm.httpx.post",
        lambda *a, **k: completion('{"edits": []}', reasoning="a" * 400, reasoning_tokens=100),
    )
    result = client.chat(system="s", user="u")
    assert isinstance(result, ChatResult)
    assert result.finish_reason == "stop"
    assert result.reasoning_tokens == 100
    assert result.reasoning_chars == 400


def test_rate_limit_is_retried(client, monkeypatch):
    responses = [
        response(429, text="slow down", headers={"retry-after": "0"}),
        completion('{"edits": []}'),
    ]
    calls = {"n": 0}

    def fake_post(*args, **kwargs):
        calls["n"] += 1
        return responses.pop(0)

    sleeps: list[float] = []
    monkeypatch.setattr("editorial.agents.llm.httpx.post", fake_post)
    monkeypatch.setattr("editorial.agents.llm.time.sleep", lambda s: sleeps.append(s))

    result = client.chat(system="s", user="u")
    assert result.text == '{"edits": []}'
    assert calls["n"] == 2
    assert sleeps == [0.0]


def test_auth_error_is_not_retried(client, monkeypatch):
    calls = {"n": 0}

    def fake_post(*args, **kwargs):
        calls["n"] += 1
        return response(401, text='{"error": "invalid key"}')

    monkeypatch.setattr("editorial.agents.llm.httpx.post", fake_post)
    with pytest.raises(LLMError) as excinfo:
        client.chat(system="s", user="u")
    assert "API key" in str(excinfo.value)
    assert calls["n"] == 1


def test_http_error_mentions_model_and_url_for_404(client, monkeypatch):
    monkeypatch.setattr(
        "editorial.agents.llm.httpx.post",
        lambda *a, **k: response(404, text='{"error": "model not found"}'),
    )
    with pytest.raises(LLMError) as excinfo:
        client.chat(system="s", user="u")
    assert "base URL and model" in str(excinfo.value)


def test_extract_json_tolerates_fences_and_preamble():
    assert extract_json('```json\n{"edits": []}\n```') == {"edits": []}
    assert extract_json('Sure. {"edits": [], "notes": ""} Hope that helps.') == {
        "edits": [],
        "notes": "",
    }


def test_extract_json_error_includes_preview():
    with pytest.raises(ValueError) as excinfo:
        extract_json("I cannot help with that request.")
    assert "did not return a JSON object" in str(excinfo.value)
    assert "I cannot help" in str(excinfo.value)
