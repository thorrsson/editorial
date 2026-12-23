"""A tiny OpenAI-compatible endpoint for demos and CI.

Not a model: it reads the target paragraphs out of the prompt and applies the
same mechanical rules as the stub editor, returning them as JSON over HTTP.
Lets you exercise the full `--live` path (settings -> client -> prompt ->
parse -> resolve) without a provider key.

    python scripts/fake_provider.py --port 8799
    EDITORIAL_CONFIG_DIR=/tmp/ed-cfg ed config set \
      --base-url http://127.0.0.1:8799/v1 --model fake --api-key test
"""

from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from editorial.agents.line_edit import IDEMPOTENT_RULES

TARGET_OPEN_RE = re.compile(r'<paragraph id="(p_[^"]+)"><!\[CDATA\[')
TARGET_CLOSE = "]]></paragraph>"


def _target_paragraphs(user_message: str):
    """Yield (paragraph_id, text) without a backtracking regex."""
    pos = 0
    while True:
        match = TARGET_OPEN_RE.search(user_message, pos)
        if match is None:
            return
        end = user_message.find(TARGET_CLOSE, match.end())
        if end < 0:
            return
        yield match.group(1), user_message[match.end() : end]
        pos = end + len(TARGET_CLOSE)


def build_reply(user_message: str) -> dict:
    edits: list[dict] = []
    for paragraph_id, text in _target_paragraphs(user_message):
        for find, replace, category, rationale in IDEMPOTENT_RULES:
            if find == replace or text.count(find) != 1:
                continue
            edits.append(
                {
                    "paragraph_id": paragraph_id,
                    "find": find,
                    "replace": replace,
                    "category": category,
                    "rationale": rationale,
                    "confidence": 0.8,
                }
            )
            break
        if len(edits) >= 4:
            break
    return {"edits": edits, "notes": "fake provider: deterministic substitutions"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # quiet
        pass

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", "/v1/health"):
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.endswith("/chat/completions"):
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return

        messages = payload.get("messages") or []
        user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
        truncate = getattr(self.server, "truncate", False)
        content = "" if truncate else json.dumps(build_reply(user))
        self._json(
            200,
            {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "created": 0,
                "model": payload.get("model", "fake"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "length" if truncate else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            },
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--truncate", action="store_true", help="simulate a reasoning model exhausting its budget")
    args = ap.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.truncate = args.truncate
    print(f"fake provider on http://{args.host}:{args.port}/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
