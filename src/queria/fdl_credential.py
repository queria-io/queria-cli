"""Hand the API token to fdl, as its credential helper for data.queria.io."""

from __future__ import annotations

import json
import os
import shlex
import tomllib
from pathlib import Path
from urllib.parse import urlparse

HELPER = "queria auth fdl-credential"

USERNAME = "queria"


def helper_for(storage: str) -> str:
    """The command fdl runs for ``storage``."""
    from queria import core

    storage = storage.rstrip("/")
    if storage == core.DEFAULT_STORAGE:
        return HELPER
    return f"queria --storage-url {shlex.quote(storage)} auth fdl-credential"


def config_path() -> Path:
    """fdl's config: ``FDL_CONFIG``, else ``$XDG_CONFIG_HOME/fdl/config.toml``."""
    if os.environ.get("FDL_CONFIG"):
        return Path(os.environ["FDL_CONFIG"])
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "fdl" / "config.toml"


def parse(request: str) -> dict[str, str]:
    """The ``key=value`` lines, up to the first blank one."""
    fields: dict[str, str] = {}
    for line in request.splitlines():
        if not line:
            break
        key, _, value = line.partition("=")
        fields[key] = value
    return fields


def answer(request: str, token: str | None, storage: str) -> str:
    """What to print for a `get`: the token for the storage host, else nothing."""
    asked = parse(request)
    host = urlparse(storage)
    if token is None or asked.get("protocol") != host.scheme or asked.get("host") != host.netloc:
        return ""
    return f"protocol={host.scheme}\nhost={host.netloc}\nusername={USERNAME}\npassword={token}\n"


def register(storage: str, path: Path | None = None) -> str:
    """Set this command as fdl's helper for ``storage``."""
    path = path or config_path()
    prefix = storage.rstrip("/")
    helper = helper_for(storage)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    credentials = tomllib.loads(text).get("credential") or {}
    if not isinstance(credentials, dict):
        raise ValueError(f"{path}: credential is not a table")
    current = credentials.get(prefix)
    if isinstance(current, dict) and current.get("helper") == helper:
        return "unchanged"
    if current is not None:
        return "kept"
    block = f"[credential.{json.dumps(prefix)}]\nhelper = {json.dumps(helper)}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    separator = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
    path.write_text(text + separator + block, encoding="utf-8")
    return "added"


# FDL 0.58+ runs an argv list and reads only the token from stdout.
DATASETS = "https://data.queria.io/datasets/"
PROCESS = ["queria", "auth", "fdl-credential", "token"]
_BLOCK = (
    "# Managed by queria login\n"
    f'["{DATASETS}"]\n'
    f"credential_process = {json.dumps(PROCESS)}\n"
)


def credentials_path() -> Path:
    custom = os.environ.get("FDL_CREDENTIALS_FILE")
    return Path(custom) if custom else Path.home() / ".config" / "fdl" / "credentials.toml"


def configure_process(*, remove: bool = False) -> str:
    """Edit only our own block in the user's FDL credential file."""
    from tempfile import NamedTemporaryFile

    path = credentials_path()
    if path.is_symlink():
        return "kept"
    if path.exists():
        if not path.is_file() or (os.name == "posix" and path.stat().st_mode & 0o077):
            return "kept"
        original = path.read_bytes()
    else:
        original = b""
    text = original.decode("utf-8")
    settings = tomllib.loads(text)
    if remove:
        if _BLOCK not in text:
            return "unchanged"
        if settings.pop(DATASETS, None) != {"credential_process": PROCESS}:
            return "kept"
        updated = text.replace(_BLOCK, "", 1)
        if tomllib.loads(updated) != settings:
            return "kept"
    else:
        for key in settings:
            url = urlparse(key)
            if (
                url.scheme == "https"
                and url.hostname == "data.queria.io"
                and url.port in (None, 443)
                and url.path.rstrip("/") in ("", "/datasets")
            ):
                if _BLOCK in text and settings.get(DATASETS) == {"credential_process": PROCESS}:
                    return "unchanged"
                return "kept"
        updated = text + ("\n" if text and not text.endswith("\n") else "") + _BLOCK
        if tomllib.loads(updated) != {**settings, DATASETS: {"credential_process": PROCESS}}:
            return "kept"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(updated.encode("utf-8"))
        if path.is_symlink() or (path.read_bytes() if path.exists() else b"") != original:
            return "kept"
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return "removed" if remove else "added"
