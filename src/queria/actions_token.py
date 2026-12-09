"""An hour's API token for a GitHub Actions job, without a stored secret."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from queria import core

AUDIENCE = "https://queria.io"
MARGIN_S = 10 * 60
_TIMEOUT_S = 30


def available() -> bool:
    """Whether this process runs in a job that may ask GitHub for an OIDC token."""
    return bool(
        os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL")
        and os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN")
    )


def _get_json(
    request: urllib.request.Request, *, opener: Callable[..., Any] = urllib.request.urlopen
) -> dict:
    with opener(request, timeout=_TIMEOUT_S) as response:
        return json.load(response)


def _oidc_token() -> str:
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    sep = "&" if "?" in url else "?"
    request = urllib.request.Request(
        f"{url}{sep}audience={urllib.parse.quote(AUDIENCE, safe='')}",
        headers={"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"},
    )
    return _get_json(request)["value"]


def _kept_path() -> Path:
    return Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "queria-token.json"


def _read_kept(path: Path, now: float) -> str | None:
    try:
        kept = json.loads(path.read_text())
        expires = datetime.fromisoformat(kept["expires_at"].replace("Z", "+00:00")).timestamp()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return kept["token"] if expires - now > MARGIN_S else None


def _keep(path: Path, answer: dict) -> None:
    path.touch(mode=0o600, exist_ok=True)
    path.write_text(json.dumps({"token": answer["token"], "expires_at": answer["expires_at"]}))


def exchange(api_url: str) -> str | None:
    """The job's token from Queria, or None when GitHub or Queria refuses."""
    path = _kept_path()
    kept = _read_kept(path, time.time())
    if kept:
        return kept
    try:
        body = json.dumps({"token": _oidc_token()}).encode()
        request = urllib.request.Request(
            f"{api_url}/api/oidc/github/token",
            data=body,
            method="POST",
            headers={
                **core.extra_headers(),
                "Content-Type": "application/json",
                "User-Agent": core.user_agent_for("queria-cli"),
            },
        )
        answer = _get_json(request, opener=core.open_api)
        _keep(path, answer)
        return answer["token"]
    except (urllib.error.URLError, OSError, KeyError, ValueError) as exc:
        print(f"queria: Queria did not exchange this job's OIDC token ({exc})", file=sys.stderr)
        return None
