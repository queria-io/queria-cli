
from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import api, auth
from queria.cli import main

ADMIN = "qk_admintoken123"


class _OrgStub(BaseHTTPRequestHandler):
    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length)) if length else None
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        self.server.calls.append((self.command, self.path, body, token))
        if self.command != "GET" and token != ADMIN:
            self._json(403, {"error": {"code": "insufficient_scope", "message": "no"}})
            return
        status, payload = self.server.routes.get((self.command, self.path), (404, None))
        if payload is None and status == 404:
            self._json(404, {"error": {"code": "not_found", "message": "Not found"}})
        elif payload is None:
            self.send_response(status)
            self.end_headers()
        else:
            self._json(status, payload)

    do_GET = do_POST = do_PATCH = do_DELETE = _handle  # noqa: N815

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def org_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _OrgStub)
    server.calls = []
    server.routes = {
        ("GET", "/api/orgs/acme/members"): (
            200,
            {"members": [{"handle": "bob", "display_name": "Bob", "role": "admin"}]},
        ),
        ("GET", "/api/orgs/acme/teams"): (
            200,
            {"teams": [{"id": "t1", "name": "data", "members": []}]},
        ),
        ("PATCH", "/api/orgs/acme/members/bob"): (204, None),
        ("DELETE", "/api/orgs/acme/members/bob"): (200, {"revoked_tokens": 2}),
        ("POST", "/api/orgs/acme/teams/t1/members"): (204, None),
    }
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    monkeypatch.setenv(api.ENV_API_URL, f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.delenv("QUERIA_TOKEN", raising=False)
    auth.set_token("qk_everyday123")
    yield server
    server.shutdown()
    server.server_close()


def _run(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    return exit_info.value.code


def test_members_list_reads_with_the_usual_token(org_api, capsys) -> None:
    assert _run(["org", "members", "list", "acme", "--format", "csv"]) == 0
    assert "bob,Bob,admin" in capsys.readouterr().out
    assert org_api.calls[0][3] == "qk_everyday123"


def test_a_change_without_the_admin_token_says_how_to_get_one(org_api, capsys) -> None:
    assert _run(["org", "members", "edit", "acme", "bob", "--role", "member"]) == 1
    assert "queria auth refresh --scopes accounts:admin" in capsys.readouterr().err


def test_a_change_uses_the_saved_admin_token(org_api, capsys) -> None:
    auth.set_admin_token(ADMIN, "2999-01-01T00:00:00Z")
    assert _run(["org", "members", "edit", "acme", "bob", "--role", "member"]) == 0
    assert org_api.calls[-1] == ("PATCH", "/api/orgs/acme/members/bob", {"role": "member"}, ADMIN)


def test_an_expired_admin_token_is_not_sent(org_api, capsys) -> None:
    auth.set_admin_token(ADMIN, "2000-01-01T00:00:00Z")
    assert _run(["org", "members", "edit", "acme", "bob", "--role", "member"]) == 1
    assert org_api.calls[-1][3] == "qk_everyday123"


def test_removing_a_member_reports_the_revoked_tokens(org_api, capsys) -> None:
    auth.set_admin_token(ADMIN, "2999-01-01T00:00:00Z")
    assert _run(["org", "members", "remove", "acme", "bob", "--yes"]) == 0
    assert "Revoked 2 organization token(s)" in capsys.readouterr().err


def test_teams_are_named_by_name_or_id(org_api) -> None:
    auth.set_admin_token(ADMIN, "2999-01-01T00:00:00Z")
    assert _run(["org", "teams", "add", "acme", "data", "bob", "--role", "maintainer"]) == 0
    assert org_api.calls[-1][:3] == (
        "POST",
        "/api/orgs/acme/teams/t1/members",
        {"member": "bob", "role": "maintainer"},
    )
    assert _run(["org", "teams", "add", "acme", "nope", "bob"]) == 1


def test_queria_token_in_the_environment_is_named_when_it_blocks_the_admin_token(
    org_api, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    auth.set_admin_token(ADMIN, "2999-01-01T00:00:00Z")
    monkeypatch.setenv("QUERIA_TOKEN", "qk_fromenv123")
    assert _run(["org", "members", "edit", "acme", "bob", "--role", "member"]) == 1
    assert "QUERIA_TOKEN is set" in capsys.readouterr().err
