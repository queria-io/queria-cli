from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from queria import auth


class _Stub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.calls.append(("GET", self.path, self.headers.get("Authorization")))
        self.server.proxy_headers.append(self.headers.get("X-Proxy"))
        self._json(200, {"value": "github-oidc"})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(("POST", self.path, body))
        self.server.user_agents.append(self.headers.get("User-Agent"))
        self.server.proxy_headers.append(self.headers.get("X-Proxy"))
        if self.server.refuse:
            self._json(403, {"error": {"code": "forbidden"}})
            return
        self._json(200, {"token": "qk_fromactions", "expires_at": "2999-01-01T00:00:00Z"})

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _Stub)
    server.calls = []
    server.user_agents = []
    server.proxy_headers = []
    server.refuse = False
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01), daemon=True
    )
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", f"{base}/oidc?api-version=2.0")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "runner-bearer")
    monkeypatch.setenv("QUERIA_API_URL", base)
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    yield server
    server.shutdown()
    server.server_close()


def test_a_job_with_id_token_gets_a_token_once(actions) -> None:
    assert auth.resolve_token() == ("qk_fromactions", "actions")
    assert auth.resolve_token() == ("qk_fromactions", "actions")
    get, post = actions.calls
    assert get == ("GET", "/oidc?api-version=2.0&audience=https%3A%2F%2Fqueria.io", "Bearer runner-bearer")
    assert post == ("POST", "/api/oidc/github/token", {"token": "github-oidc"})
    assert actions.user_agents[0].startswith("queria-cli/")


def test_extra_headers_go_to_queria_only(actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUERIA_EXTRA_HEADERS", "X-Proxy: secret")
    assert auth.resolve_token() == ("qk_fromactions", "actions")
    assert actions.proxy_headers == [None, "secret"]


def test_a_set_token_wins_over_the_job(actions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "qk_set")
    assert auth.resolve_token() == ("qk_set", "env")
    monkeypatch.setenv("QUERIA_TOKEN", "")
    assert auth.resolve_token() == (None, "env")
    assert actions.calls == []


def test_a_refused_exchange_leaves_the_run_anonymous(
    actions, capsys: pytest.CaptureFixture[str]
) -> None:
    actions.refuse = True
    assert auth.resolve_token() == (None, None)
    assert "did not exchange" in capsys.readouterr().err


def test_outside_actions_nothing_is_asked() -> None:
    assert auth.resolve_token() == (None, None)
