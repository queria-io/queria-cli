from __future__ import annotations

import functools
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import auth, login
from queria.cli import main


class _ExchangeStub(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length))
        self.server.received_codes.append(body.get("code"))
        self.server.received_device_ids.append(body.get("device_id"))
        self.server.received_verifiers.append(body.get("code_verifier"))
        status, payload = self.server.response
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def exchange_server(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _ExchangeStub)
    server.response = (200, {"token": "qk_testtoken123", "name": "CLI (test)"})
    server.received_codes = []
    server.received_device_ids = []
    server.received_verifiers = []
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    monkeypatch.setenv(
        login.ENV_LOGIN_URL, f"http://127.0.0.1:{server.server_address[1]}"
    )
    yield server
    server.shutdown()
    server.server_close()


def _fake_browser(query_overrides: dict[str, str] | None = None):
    def fake_open(url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        fake_open.challenges.append(params.get("code_challenge"))
        query = {"code": "browser-code-1234567890", "state": params.get("state", "")}
        query.update(query_overrides or {})
        callback = (
            f"http://127.0.0.1:{params['port']}/callback?"
            + urllib.parse.urlencode(query)
        )

        def visit() -> None:
            try:
                with urllib.request.urlopen(callback) as response:
                    response.read()
            except urllib.error.HTTPError:
                pass

        threading.Thread(target=visit, daemon=True).start()
        return True

    fake_open.challenges = []
    return fake_open


@pytest.fixture(autouse=True)
def interactive_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)


def test_login_browser_flow_saves_token(
    exchange_server, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    browser = _fake_browser()
    monkeypatch.setattr(login.webbrowser, "open", browser)
    main(["login"])
    assert auth.resolve_token() == ("qk_testtoken123", "config")
    assert exchange_server.received_codes == ["browser-code-1234567890"]
    # PKCE: the URL carries the challenge of the verifier the exchange then shows
    (verifier,) = exchange_server.received_verifiers
    assert browser.challenges == [login._challenge_of(verifier)]
    out = capsys.readouterr().out
    assert "Logged in" in out
    assert "90 days" in out
    from queria import fdl_credential

    assert fdl_credential.HELPER in fdl_credential.config_path().read_text()
    assert fdl_credential.DATASETS in fdl_credential.credentials_path().read_text()


def test_login_sends_the_same_device_id_every_time(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(login.webbrowser, "open", _fake_browser())
    main(["login"])
    main(["logout"])
    main(["login"])
    first, second = exchange_server.received_device_ids
    assert first == second == auth.read_config()["device_id"]
    assert len(first) >= 16


def test_login_rejects_state_mismatch(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        login.webbrowser, "open", _fake_browser({"state": "wrong-state"})
    )
    monkeypatch.setattr(login, "_TIMEOUT_S", 0.5)
    with pytest.raises(SystemExit, match="timed out"):
        main(["login"])
    assert auth.resolve_token() == (None, None)
    assert exchange_server.received_codes == []


def test_login_times_out_without_callback(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(login.webbrowser, "open", lambda url: True)
    monkeypatch.setattr(login, "_TIMEOUT_S", 0.2)
    with pytest.raises(SystemExit, match="timed out"):
        main(["login"])
    assert auth.resolve_token() == (None, None)


def test_login_reports_exchange_error(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange_server.response = (400, {"error": "invalid_or_expired_code"})
    monkeypatch.setattr(login.webbrowser, "open", _fake_browser())
    with pytest.raises(SystemExit, match="invalid_or_expired_code"):
        main(["login"])
    assert auth.resolve_token() == (None, None)


def test_login_rejects_malformed_token(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange_server.response = (200, {"token": "bad'; DROP SECRET x; --"})
    monkeypatch.setattr(login.webbrowser, "open", _fake_browser())
    with pytest.raises(SystemExit, match="invalid token"):
        main(["login"])
    assert auth.resolve_token() == (None, None)


def test_login_no_browser_prompts_for_code(
    exchange_server, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(
        "builtins.input", lambda prompt="": "pasted-code-1234567890"
    )
    main(["login", "--no-browser"])
    assert auth.resolve_token() == ("qk_testtoken123", "config")
    assert exchange_server.received_codes == ["pasted-code-1234567890"]
    assert "/cli-auth?name=" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["login"], ["login", "--no-browser"]])
def test_login_refuses_without_a_terminal_instead_of_blocking(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr(
        login.webbrowser, "open", lambda url: pytest.fail("opened a browser")
    )
    with pytest.raises(SystemExit, match="interactive terminal"):
        main(argv)
    assert auth.resolve_token() == (None, None)


def test_logout_removes_token(capsys) -> None:
    auth.set_token("qk_tok123")
    main(["logout"])
    assert auth.resolve_token() == (None, None)
    out = capsys.readouterr().out
    assert "Token removed" in out
    assert "profile/api-keys" in out


def test_logout_without_token(capsys) -> None:
    main(["logout"])
    assert "No token" in capsys.readouterr().out


def test_refresh_saves_the_admin_token_next_to_the_everyday_one(
    exchange_server, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    auth.set_token("qk_everyday123")
    exchange_server.response = (
        200,
        {
            "token": "qk_admintoken123",
            "scopes": ["accounts:admin"],
            "expires_at": "2999-01-01T00:00:00.000Z",
        },
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "pasted-code-1234567890")
    main(["auth", "refresh", "--scopes", "accounts:admin", "--no-browser"])
    assert auth.resolve_token() == ("qk_everyday123", "config")
    assert auth.admin_token()[0] == "qk_admintoken123"
    out = capsys.readouterr().out
    assert "scopes=accounts%3Aadmin" in out or "scopes=accounts:admin" in out
    assert "1 hour" in out


def test_refresh_refuses_a_token_without_the_scope(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt="": "pasted-code-1234567890")
    with pytest.raises(SystemExit, match="did not issue"):
        main(["auth", "refresh", "--scopes", "accounts:admin", "--no-browser"])
    assert auth.admin_token() == (None, None)
    assert auth.resolve_token() == ("qk_testtoken123", "config")


def test_refresh_refuses_an_unreadable_expiry(
    exchange_server, monkeypatch: pytest.MonkeyPatch
) -> None:
    exchange_server.response = (
        200,
        {"token": "qk_admintoken123", "scopes": ["accounts:admin"], "expires_at": "2999-01-01T00:00:00"},
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": "pasted-code-1234567890")
    with pytest.raises(SystemExit, match="unreadable expiry"):
        main(["auth", "refresh", "--scopes", "accounts:admin", "--no-browser"])
    assert auth.admin_token() == (None, None)


def test_login_site_defaults_to_production(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv(login.ENV_LOGIN_URL, raising=False)
    monkeypatch.delenv("QUERIA_API_URL", raising=False)
    assert login.login_site() == "https://queria.io"


def test_login_site_follows_api_url(monkeypatch: pytest.MonkeyPatch):
    # A token is only accepted by the deployment that issued it, so the login
    # has to happen where the API calls go.
    monkeypatch.delenv(login.ENV_LOGIN_URL, raising=False)
    monkeypatch.setenv("QUERIA_API_URL", "https://other.example/")
    assert login.login_site() == "https://other.example"


def test_login_url_wins_over_api_url(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(login.ENV_LOGIN_URL, "https://login.example")
    monkeypatch.setenv("QUERIA_API_URL", "https://other.example")
    assert login.login_site() == "https://login.example"
