"""Sending the user's own words to Queria (requests, defects, docs errors)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from queria import auth, telemetry

DEFAULT_ENDPOINT = "https://telemetry.queria.io/feedback"

_TIMEOUT_SECONDS = 10.0

KINDS = (
    "dataset_request",
    "data_issue",
    "docs_issue",
    "cli_issue",
    "other",
)

DEFAULT_KIND = "other"

MAX_MESSAGE_CHARS = 4000

PRIVACY_URL = "https://queria.io/legal/privacy-policy"

class FeedbackError(Exception):
    """A submission failed."""


def _endpoint() -> str:
    return os.environ.get("QUERIA_FEEDBACK_URL", DEFAULT_ENDPOINT)


_TOKEN_PATTERN = re.compile(r"qk_[A-Za-z0-9_-]{16,}")

_SECRET_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"aws_secret_access_key", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def scrub_check(message: str) -> str | None:
    """Reason to refuse ``message``, or ``None`` when it is safe to send."""
    if not message.strip():
        return "the message is empty"
    if len(message) > MAX_MESSAGE_CHARS:
        return (
            f"the message is {len(message)} characters, "
            f"over the {MAX_MESSAGE_CHARS} limit; please shorten it"
        )

    token, _ = auth.resolve_token()
    if token and token in message:
        return (
            "the message contains your configured API token; "
            "remove it before sending"
        )
    if _TOKEN_PATTERN.search(message):
        return (
            "the message looks like it contains a Queria API token (qk_...); "
            "remove it before sending"
        )
    for pattern in _SECRET_PATTERNS:
        if pattern.search(message):
            return (
                "the message looks like it contains a credential; "
                "remove it before sending"
            )
    return None


def build_payload(
    kind: str,
    message: str,
    *,
    submitted_via: str,
    frontend: str,
    version: str,
    dataset: str = "",
) -> dict:
    """Assemble exactly what will be POSTed."""
    if kind not in KINDS:
        raise FeedbackError(f"unknown kind {kind!r}; expected one of {', '.join(KINDS)}")
    payload = {
        "client_id": telemetry._client_id(),
        "kind": kind,
        "message": message.strip(),
        "submitted_via": submitted_via,
        "frontend": frontend,
        "app_version": version,
        "agent": telemetry.agent_context(),
    }
    if dataset:
        payload["dataset"] = dataset
    return payload


def preview(payload: dict) -> str:
    """Human-readable rendering of the payload."""
    lines = [f"  {key}: {payload[key]}" for key in sorted(payload) if key != "message"]
    return "\n".join(
        [
            f"To: {_endpoint()}",
            *lines,
            "  message: |",
            *[f"    {line}" for line in payload["message"].splitlines()],
        ]
    )


def submit(payload: dict, *, token: str | None = None) -> str:
    """POST the payload synchronously and return the stored feedback id."""
    if token is None:
        token, _ = auth.resolve_token()

    frontend = payload.get("frontend", "cli")
    version = payload.get("app_version", "0")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"queria-{frontend}/{version}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(_endpoint(), data=body, headers=headers)

    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            return _feedback_id(response.read())
    except urllib.error.HTTPError as exc:
        raise FeedbackError(_http_error_message(exc)) from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise FeedbackError(f"could not reach {_endpoint()}: {exc}") from exc


def _feedback_id(raw: bytes) -> str:
    try:
        return str(json.loads(raw).get("id", ""))
    except (ValueError, AttributeError):
        return ""


def _http_error_message(exc: urllib.error.HTTPError) -> str:
    detail = ""
    try:
        error = json.loads(exc.read()).get("error", {})
        detail = str(error.get("message", "")) or str(error.get("code", ""))
    except (ValueError, AttributeError, OSError):
        pass
    if exc.code == 429:
        return detail or "too many submissions, please try again later"
    if exc.code == 503:
        return detail or "feedback is temporarily unavailable, please try again later"
    return detail or f"the endpoint returned HTTP {exc.code}"
