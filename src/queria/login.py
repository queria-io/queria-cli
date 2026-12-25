"""Browser-based login flow (``queria login``)."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from queria import api, auth, core

DEFAULT_LOGIN_URL = "https://queria.io"
ENV_LOGIN_URL = "QUERIA_LOGIN_URL"



def login_site() -> str:
    """The site that approves the login.

    ``QUERIA_LOGIN_URL`` wins. Without it, the login follows ``QUERIA_API_URL``,
    so a CLI pointed at another deployment logs in there: a token issued by one
    deployment is not accepted by another.
    """
    return (
        os.environ.get(ENV_LOGIN_URL)
        or os.environ.get(api.ENV_API_URL)
        or DEFAULT_LOGIN_URL
    ).rstrip("/")


_TIMEOUT_S = 300
_NAME_MAX = 32

_PAGE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>queria login</title></head>
<body style="font-family: system-ui, sans-serif; margin: 4rem auto; max-width: 32rem">
<h1 style="font-size: 1.25rem">{title}</h1><p>{body}</p>
</body></html>"""


def _page(title: str, body: str) -> bytes:
    return _PAGE_HTML.format(title=title, body=body).encode()


class _CallbackServer(HTTPServer):
    def __init__(self, expected_state: str) -> None:
        super().__init__(("127.0.0.1", 0), _CallbackHandler)
        self.expected_state = expected_state
        self.code: str | None = None


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackServer

    def do_GET(self) -> None:  # noqa: N802
        url = urllib.parse.urlsplit(self.path)
        if url.path != "/callback":
            self._respond(404, _page("Not found", "This page does not exist."))
            return
        params = urllib.parse.parse_qs(url.query)
        code = (params.get("code") or [""])[0]
        state = (params.get("state") or [""])[0]
        if not code or not secrets.compare_digest(state, self.server.expected_state):
            self._respond(
                400,
                _page(
                    "Login failed",
                    "The request did not come from this CLI session. "
                    "Close this tab and run the command again.",
                ),
            )
            return
        self.server.code = code
        self._respond(
            200,
            _page(
                "Login complete",
                "You are logged in. Close this tab and return to the terminal.",
            ),
        )

    def _respond(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


def _wait_for_code(server: _CallbackServer, timeout_s: float) -> str | None:
    deadline = time.monotonic() + timeout_s
    while server.code is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        server.timeout = remaining
        server.handle_request()
    return server.code


def _challenge_of(verifier: str) -> str:
    """PKCE S256 challenge: base64url (no padding) of the verifier's sha256."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _key_name() -> str:
    return f"CLI ({socket.gethostname()})"[:_NAME_MAX]


def _exchange(
    login_url: str,
    code: str,
    verifier: str,
    device_id: str,
    extra: dict[str, str],
    command: str = "queria login",
) -> dict:
    request = urllib.request.Request(
        f"{login_url}/api/cli-auth/exchange",
        data=json.dumps({"code": code, "code_verifier": verifier, "device_id": device_id}).encode(),
        headers={
            **extra,
            "Content-Type": "application/json",
            "User-Agent": core.user_agent_for("queria-cli"),
        },
        method="POST",
    )
    try:
        with core.open_api(request, timeout=30) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            error = json.load(exc).get("error", "")
        except (json.JSONDecodeError, OSError):
            error = ""
        detail = error or f"HTTP {exc.code}"
        raise RuntimeError(
            f"login failed: {detail}. Run `{command}` again."
        ) from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"login failed: could not reach {login_url} ({exc})") from exc
    token = payload.get("token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise RuntimeError("login failed: the server returned no token")
    return payload


NOT_INTERACTIVE = (
    "`queria login` needs a person at an interactive terminal: it opens a "
    "browser and waits for the approval to come back. Ask the user to run "
    "`queria login` themselves, or supply a token without it -- create one at "
    "https://queria.io/profile/api-keys and pass it as QUERIA_TOKEN, or save "
    "it with `queria auth set-token <token>`. Reading the data needs no token "
    "at all; one only raises the rate limit."
)


def _refresh_command(scopes: tuple[str, ...]) -> str:
    return "queria auth refresh --scopes " + ",".join(scopes)


def _not_interactive_refresh(scopes: tuple[str, ...]) -> str:
    return (
        f"`{_refresh_command(scopes)}` needs a person at an interactive "
        "terminal: it opens a browser for them to approve the token. Ask the "
        "user to run it themselves, then run your command again within the hour."
    )


def run(no_browser: bool = False, scopes: tuple[str, ...] = ()) -> None:
    """Run the interactive login flow and save the resulting token."""
    if not sys.stdin.isatty():
        sys.exit(NOT_INTERACTIVE if not scopes else _not_interactive_refresh(scopes))

    login_url = login_site()
    name = urllib.parse.quote(_key_name())
    verifier = secrets.token_urlsafe(32)
    query = f"name={name}&code_challenge={_challenge_of(verifier)}" + (f"&scopes={','.join(scopes)}" if scopes else "")
    command = _refresh_command(scopes) if scopes else "queria login"
    try:
        extra = core.extra_headers()
    except ValueError as exc:
        sys.exit(str(exc))

    if no_browser:
        url = f"{login_url}/cli-auth?{query}"
        print(
            "Open this URL in a browser, approve the request, then paste "
            f"the code shown:\n\n  {url}\n",
            flush=True,
        )
        try:
            code = input("Code: ").strip()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nlogin cancelled")
        if not code:
            sys.exit("no code entered")
    else:
        state = secrets.token_urlsafe(32)
        server = _CallbackServer(state)
        try:
            port = server.server_address[1]
            url = f"{login_url}/cli-auth?port={port}&state={state}&{query}"
            print(
                f"Your browser has been opened to authorize the CLI:\n\n  {url}\n",
                flush=True,
            )
            if not webbrowser.open(url):
                print(
                    "Could not open a browser automatically; open the URL above "
                    "manually, or run `queria login --no-browser`.",
                    file=sys.stderr,
                )
            print("Waiting for approval in the browser...", flush=True)
            code = _wait_for_code(server, _TIMEOUT_S)
        finally:
            server.server_close()
        if code is None:
            sys.exit(
                f"login timed out after 5 minutes; run `{command}` again "
                f"or add --no-browser"
            )

    try:
        payload = _exchange(login_url, code, verifier, auth.device_id(), extra, command)
        token = payload["token"]
        auth.validate_token(token)
        if scopes:
            if payload.get("scopes") != list(scopes):
                path = auth.set_token(token)
                raise RuntimeError(
                    f"`{command}` failed: queria.io did not issue a token with "
                    f"{', '.join(scopes)}, only an everyday token, which "
                    f"replaced your saved token in {path}."
                )
            path = auth.set_admin_token(token, str(payload.get("expires_at")))
        else:
            path = auth.set_token(token)
    except (RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
    if scopes:
        print(f"Token with {', '.join(scopes)} saved to {path} (readable only by you).")
        print(
            "It expires in 1 hour and is used only by the commands that need it "
            "(`dataset transfer` and `report transfer`); your other token stays as it is."
        )
        return
    print(f"Logged in. Token saved to {path} (readable only by you).")
    print("The token expires in 90 days; run `queria login` again to renew it.")
    print(
        "The token is a secret: read it with `queria auth status`, which "
        "shows only its first characters, rather than printing the file."
    )
