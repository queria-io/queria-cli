"""API token resolution and config file management."""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib  # type: ignore[no-redef]

ENV_VAR = "QUERIA_TOKEN"

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_token(token: str) -> None:
    """Reject tokens containing anything but alphanumerics, ``_`` and ``-``."""
    if not _TOKEN_RE.match(token):
        raise ValueError(
            "invalid token: only alphanumerics, '_' and '-' are allowed"
        )


def config_path() -> Path:
    """Path of the queria config file, honoring ``$XDG_CONFIG_HOME``."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "queria" / "config.toml"


def read_config() -> dict:
    """Read the config file; missing or unreadable files yield ``{}``."""
    try:
        with open(config_path(), "rb") as f:
            return tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _write_config(config: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for key, value in config.items():
        if isinstance(value, bool):
            lines.append(f"{key} = {str(value).lower()}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        elif isinstance(value, str):
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(f"{line}\n" for line in lines))
    path.chmod(0o600)
    return path


def set_token(token: str) -> Path:
    """Validate ``token`` and persist it to the config file."""
    validate_token(token)
    config = read_config()
    config["token"] = token
    config.pop(CHAT_CONVERSATION_KEY, None)
    return _write_config(config)


_DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


def device_id() -> str:
    """Return this machine's device id, creating it on first use."""
    config = read_config()
    current = config.get("device_id")
    if isinstance(current, str) and _DEVICE_ID_RE.match(current):
        return current
    config["device_id"] = secrets.token_urlsafe(16)
    _write_config(config)
    return config["device_id"]


CHAT_CONVERSATION_KEY = "chat_conversation"


def last_chat() -> str | None:
    value = read_config().get(CHAT_CONVERSATION_KEY)
    return value if isinstance(value, str) and value else None


def set_last_chat(conversation_id: str) -> None:
    config = read_config()
    config[CHAT_CONVERSATION_KEY] = conversation_id
    _write_config(config)


def clear_token() -> bool:
    """Remove the token (and any admin token) from the config file."""
    config = read_config()
    keys = [key for key in ("token", ADMIN_TOKEN_KEY, ADMIN_EXPIRES_KEY) if key in config]
    config.pop(CHAT_CONVERSATION_KEY, None)
    if not keys:
        return False
    for key in keys:
        del config[key]
    _write_config(config)
    return "token" in keys or ADMIN_TOKEN_KEY in keys


ADMIN_TOKEN_KEY = "admin_token"
ADMIN_EXPIRES_KEY = "admin_token_expires_at"

SCOPES = ("accounts:admin",)


def _parse_expiry(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def set_admin_token(token: str, expires_at: str) -> Path:
    """Save the organization admin token and when it expires (ISO 8601)."""
    validate_token(token)
    if _parse_expiry(expires_at) is None:
        raise ValueError(f"the server returned an unreadable expiry: {expires_at!r}")
    config = read_config()
    config[ADMIN_TOKEN_KEY] = token
    config[ADMIN_EXPIRES_KEY] = expires_at
    return _write_config(config)


def admin_token(now: datetime | None = None) -> tuple[str | None, datetime | None]:
    """The saved admin token and its expiry, or ``(None, expiry)`` once expired."""
    config = read_config()
    token = config.get(ADMIN_TOKEN_KEY)
    expires = _parse_expiry(config.get(ADMIN_EXPIRES_KEY))
    if expires is None:
        return None, None
    if not isinstance(token, str) or not token:
        return None, expires
    if expires <= (now or datetime.now(timezone.utc)):
        return None, expires
    return token, expires


def resolve_token(flag: str | None = None) -> tuple[str | None, str | None]:
    """Resolve the API token as ``(token, source)``."""
    if flag:
        return flag, "flag"
    env = os.environ.get(ENV_VAR)
    if env is not None:
        return (env, "env") if env else (None, "env")
    token = read_config().get("token")
    if isinstance(token, str) and token:
        return token, "config"
    from queria import actions_token

    if actions_token.available():
        api_url = (os.environ.get("QUERIA_API_URL") or "https://queria.io").rstrip("/")
        exchanged = actions_token.exchange(api_url)
        if exchanged:
            return exchanged, "actions"
    return None, None
