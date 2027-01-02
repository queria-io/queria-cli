"""Opt-out command usage telemetry."""

from __future__ import annotations

import json
import os
import sys
import threading
import urllib.request
import uuid

from queria import auth

DEFAULT_ENDPOINT = "https://telemetry.queria.io"

_TIMEOUT_SECONDS = 2.0

NOTICE = (
    "queria collects usage data (including command name and version) to "
    "improve the tool. Opt out with `queria telemetry disable` or "
    "DO_NOT_TRACK=1. Details: https://docs.queria.io/telemetry"
)

_AGENT_ENV_VARS = {
    "CLAUDECODE": "claude-code",
    "CODEX_SANDBOX": "codex",
}


def _endpoint() -> str:
    return os.environ.get("QUERIA_TELEMETRY_URL", DEFAULT_ENDPOINT)


def enabled() -> bool:
    """Whether telemetry may be sent (not opted out)."""
    if os.environ.get("DO_NOT_TRACK") or os.environ.get("QUERIA_NO_TELEMETRY"):
        return False
    return auth.read_config().get("telemetry", True) is not False


def disable() -> None:
    """Persist the opt-out in the config file."""
    config = auth.read_config()
    config["telemetry"] = False
    config.pop("telemetry_sql", None)
    auth._write_config(config)


def enable() -> None:
    """Remove a persisted opt-out."""
    config = auth.read_config()
    config.pop("telemetry", None)
    config.pop("telemetry_sql", None)
    auth._write_config(config)


def _client_id() -> str:
    config = auth.read_config()
    client_id = config.get("telemetry_id")
    if isinstance(client_id, str) and client_id:
        return client_id
    client_id = uuid.uuid4().hex
    config["telemetry_id"] = client_id
    try:
        auth._write_config(config)
    except OSError:
        pass
    return client_id


def show_notice_once() -> None:
    """Print the first-run notice to stderr (once, tracked in the config)."""
    if not enabled():
        return
    config = auth.read_config()
    if config.get("telemetry_notice_shown") is True:
        return
    config["telemetry_notice_shown"] = True
    try:
        auth._write_config(config)
    except OSError:
        return
    print(NOTICE, file=sys.stderr)


def agent_context() -> str:
    """Name of the agent runtime driving this process, or ``""``."""
    for var, name in _AGENT_ENV_VARS.items():
        if os.environ.get(var):
            return name
    return ""


def track_command(
    command: str,
    *,
    frontend: str,
    version: str,
    success: bool,
    dataset: str = "",
) -> threading.Thread | None:
    """Send one ``cli_command`` event in a background thread."""
    if not enabled():
        return None

    payload = {
        "client_id": _client_id(),
        "events": [
            {
                "name": "cli_command",
                "params": {
                    "command": command,
                    "frontend": frontend,
                    "app_version": version,
                    "success": "true" if success else "false",
                    "dataset": dataset,
                    "agent": agent_context(),
                },
            }
        ],
    }
    token, _ = auth.resolve_token()

    user_agent = f"queria-{frontend}/{version}"

    return _send("/", payload, token, user_agent)


def _send(
    path: str, payload: dict, token: str | None, user_agent: str
) -> threading.Thread:
    url = _endpoint().rstrip("/") + path
    thread = threading.Thread(target=_post, args=(url, payload, token, user_agent))
    thread.start()
    return thread


def _post(url: str, payload: dict, token: str | None, user_agent: str) -> None:
    try:
        headers = {"Content-Type": "application/json", "User-Agent": user_agent}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace"),
            headers=headers,
        )
        urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS).close()
    except Exception:  # noqa: BLE001
        pass
