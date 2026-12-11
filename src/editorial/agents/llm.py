"""Model access behind a narrow interface.

Any OpenAI-compatible endpoint works (OpenAI, DeepSeek, OpenRouter, vLLM,
LiteLLM, a self-hosted gateway). Keeping this interface small means a house that
requires self-hosting can swap the endpoint without touching editorial logic.

Reasoning models (DeepSeek's flash/reasoner models, o-series, etc.) put their
thinking in `reasoning_content` and only the final answer in `content`. If the
output budget is consumed by reasoning, `content` comes back empty with
`finish_reason="length"`. That is a configuration problem, not a JSON problem,
and it is reported as such.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Protocol

import httpx
from pydantic import BaseModel

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3


class ChatResult(BaseModel):
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    finish_reason: str = ""
    reasoning_tokens: int = 0
    reasoning_chars: int = 0


class LLMError(RuntimeError):
    """A provider call failed. Carries usage so failed runs still report cost."""

    def __init__(self, message: str, *, tokens_in: int = 0, tokens_out: int = 0):
        super().__init__(message)
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out


class ModelTruncated(LLMError):
    """The model hit its output limit before finishing (usually reasoning)."""


class ModelEmptyResponse(LLMError):
    """The provider returned no content at all."""


class LLMConfigError(RuntimeError):
    pass


class LLMClient(Protocol):
    name: str

    def chat(
        self,
        *,
        system: str,
        user: str,
        model: str | None = None,
        max_tokens: int = 8000,
        temperature: float = 0.2,
    ) -> ChatResult: ...


class OpenAICompatibleClient:
    name = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        default_model: str,
        timeout: float = 180.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.default_model = default_model
        self.timeout = timeout

    def chat(
        self,
        *,
        system: str,
        user: str,
        model: str | None = None,
        max_tokens: int = 8000,
        temperature: float = 0.2,
    ) -> ChatResult:
        payload = {
            "model": model or self.default_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        resp = self._post(payload)

        if resp.status_code >= 400:
            raise LLMError(self._http_error(resp))

        data = resp.json()
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected model response shape: {str(data)[:400]}") from exc

        usage = data.get("usage") or {}
        tokens_in = int(usage.get("prompt_tokens") or 0)
        tokens_out = int(usage.get("completion_tokens") or 0)
        details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = int(details.get("reasoning_tokens") or 0)
        reasoning_text = message.get("reasoning_content") or ""
        content = message.get("content") or ""
        finish = choice.get("finish_reason") or ""

        if not content.strip():
            spent = (
                f"{tokens_out} output tokens"
                + (f" ({reasoning_tokens} on reasoning)" if reasoning_tokens else "")
                if tokens_out
                else "the output budget"
            )
            if finish == "length":
                raise ModelTruncated(
                    f"the model used {spent} without producing a final answer. "
                    f"Increase 'Max output tokens' in Settings (this call requested {max_tokens}).",
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                )
            raise ModelEmptyResponse(
                f"the model returned no content (finish_reason={finish!r}, "
                f"reasoning {len(reasoning_text)} chars).",
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            )

        if finish == "length":
            raise ModelTruncated(
                f"the output was cut off at the {max_tokens}-token limit before the answering "
                f"JSON was complete. Increase 'Max output tokens' in Settings.",
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            )

        return ChatResult(
            text=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            finish_reason=finish,
            reasoning_tokens=reasoning_tokens,
            reasoning_chars=len(reasoning_text),
        )

    def _post(self, payload: dict) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(MAX_ATTEMPTS):
            try:
                resp = httpx.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout,
                )
            except httpx.TimeoutException as exc:
                raise LLMError(
                    f"model request timed out after {self.timeout:.0f}s. "
                    "For a long run, edit one chapter at a time."
                ) from exc
            except httpx.HTTPError as exc:
                raise LLMError(f"model request failed: {exc}") from exc

            if resp.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                delay = min(30.0, float(2**attempt))
                retry_after = resp.headers.get("retry-after")
                if retry_after and retry_after.replace(".", "", 1).isdigit():
                    delay = min(60.0, float(retry_after))
                time.sleep(delay)
                last_error = LLMError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                continue
            return resp

        raise last_error or LLMError("model request failed")

    @staticmethod
    def _http_error(resp: httpx.Response) -> str:
        body = (resp.text or "").strip()
        hint = ""
        if resp.status_code == 401:
            hint = " Check the API key in Settings."
        elif resp.status_code == 402:
            hint = " The provider reports an account/billing problem."
        elif resp.status_code == 404:
            hint = " Check the base URL and model name."
        elif resp.status_code == 429:
            hint = " Rate limited; try a smaller chapter or retry shortly."
        elif resp.status_code == 400 and "max_tokens" in body.lower():
            hint = " The provider rejected max_tokens; lower it in Settings."
        return f"provider returned HTTP {resp.status_code}.{hint} {body[:500]}".strip()


def from_env(model: str | None = None) -> LLMClient:
    base_url = os.environ.get("EDITORIAL_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
    api_key = os.environ.get("EDITORIAL_API_KEY") or os.environ.get("OPENAI_API_KEY")
    model = model or os.environ.get("EDITORIAL_MODEL")

    missing = [
        name
        for name, value in (
            ("EDITORIAL_BASE_URL (or OPENAI_BASE_URL)", base_url),
            ("EDITORIAL_API_KEY (or OPENAI_API_KEY)", api_key),
            ("EDITORIAL_MODEL", model),
        )
        if not value
    ]
    if missing:
        raise LLMConfigError(
            "Live editing needs: " + ", ".join(missing) + ". "
            "Set them, or run with --stub to exercise the pipeline without a model."
        )

    return OpenAICompatibleClient(
        base_url=base_url,  # type: ignore[arg-type]
        api_key=api_key,  # type: ignore[arg-type]
        default_model=model,  # type: ignore[arg-type]
    )


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def extract_json(text: str) -> dict:
    """Parse a JSON object out of a model response, tolerating fences/preamble."""
    cleaned = _FENCE_RE.sub("", text.strip()).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            preview = cleaned[:240].replace("\n", " ")
            raise ValueError(f"model returned malformed JSON ({exc}); started: {preview!r}") from exc
    preview = cleaned[:240].replace("\n", " ")
    raise ValueError(f"model did not return a JSON object; started: {preview!r}")
