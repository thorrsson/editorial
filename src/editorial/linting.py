"""Optional external linters.

Both are local-only. LanguageTool is an HTTP service on loopback; Vale is a
binary. Neither is bundled. If unavailable, the copy pass still runs its
built-in rules. Findings are converted to copy edits only when the linter
suggests a replacement.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


class LinterUnavailable(RuntimeError):
    pass


@dataclass
class LintFinding:
    start: int  # 0-based offset in the supplied text
    end: int
    replacement: str
    rule: str
    message: str
    confidence: float = 0.7


class LanguageToolLinter:
    name = "languagetool"

    def __init__(
        self,
        base_url: str | None = None,
        *,
        language: str = "en-US",
        timeout: float = 15.0,
    ):
        self.base_url = (
            base_url
            or os.environ.get("EDITORIAL_LANGUAGETOOL_URL")
            or "http://127.0.0.1:8081"
        ).rstrip("/")
        host = (urlparse(self.base_url).hostname or "").lower()
        if host not in LOOPBACK:
            raise ValueError("LanguageTool must be a loopback URL; manuscripts should not leave the machine")
        self.language = language
        self.timeout = timeout

    def check(self, text: str) -> list[LintFinding]:
        try:
            response = httpx.post(
                f"{self.base_url}/v2/check",
                data={"text": text, "language": self.language},
                timeout=self.timeout,
            )
        except httpx.HTTPError as exc:
            raise LinterUnavailable(f"LanguageTool unreachable at {self.base_url}") from exc
        if response.status_code >= 400:
            raise LinterUnavailable(f"LanguageTool returned HTTP {response.status_code}")

        findings: list[LintFinding] = []
        for match in response.json().get("matches", []):
            replacements = match.get("replacements") or []
            if not replacements:
                continue
            start = int(match.get("offset", 0))
            length = int(match.get("length", 0))
            rule = (match.get("rule") or {}).get("id", "languagetool")
            findings.append(
                LintFinding(
                    start=start,
                    end=start + length,
                    replacement=str(replacements[0].get("value", "")),
                    rule=rule,
                    message=match.get("message", ""),
                    confidence=0.7,
                )
            )
        return findings


class ValeLinter:
    name = "vale"

    def __init__(self, binary: str | None = None):
        self.binary = binary or shutil.which("vale") or ""
        if not self.binary:
            raise LinterUnavailable("vale is not installed")

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("vale"))

    def check(self, text: str) -> list[LintFinding]:
        with tempfile.TemporaryDirectory(prefix="editorial-vale-") as tmp:
            root = Path(tmp)
            (root / ".vale.ini").write_text(
                "MinAlertLevel = suggestion\n[*.md]\nBasedOnStyles = Vale\n",
                encoding="utf-8",
            )
            (root / "doc.md").write_text(text, encoding="utf-8")
            try:
                proc = subprocess.run(
                    [self.binary, "--output=JSON", "doc.md"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise LinterUnavailable(f"vale failed: {exc}") from exc
            if proc.returncode not in (0, 1):
                raise LinterUnavailable(f"vale returned {proc.returncode}: {proc.stderr[:200]}")
            try:
                payload = json.loads(proc.stdout or "{}")
            except json.JSONDecodeError as exc:
                raise LinterUnavailable("vale did not return JSON") from exc

        alerts = []
        for value in payload.values():
            if isinstance(value, list):
                alerts.extend(value)

        findings: list[LintFinding] = []
        for alert in alerts:
            action = alert.get("Action") or {}
            if action.get("Name") != "replace":
                continue
            params = action.get("Params") or []
            if not params:
                continue
            span = alert.get("Span") or []
            if len(span) != 2:
                continue
            start, end = int(span[0]) - 1, int(span[1])  # Vale spans are 1-based inclusive
            findings.append(
                LintFinding(
                    start=max(0, start),
                    end=end,
                    replacement=str(params[0]),
                    rule=alert.get("Check", "vale"),
                    message=alert.get("Message", ""),
                    confidence=0.7,
                )
            )
        return findings


def build_linters() -> list:
    mode = os.environ.get("EDITORIAL_LINTERS", "auto").strip().lower()
    if mode == "off":
        return []
    wanted = None if mode in ("", "auto") else {p.strip() for p in mode.split(",")}
    linters: list = []
    if (wanted is None or "vale" in wanted) and ValeLinter.available():
        linters.append(ValeLinter())
    lt_configured = bool(os.environ.get("EDITORIAL_LANGUAGETOOL_URL")) or (
        wanted is not None and "languagetool" in wanted
    )
    if lt_configured:
        linters.append(LanguageToolLinter())
    return linters
