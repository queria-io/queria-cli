from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import api, cli


class _Stub(BaseHTTPRequestHandler):
    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length)) if length else {}
        self.server.calls.append((self.command, self.path, body))
        status, payload = self.server.replies.get(
            (self.command, self.path.split("?")[0]), (200, {"grants": []})
        )
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_PUT = do_POST = do_DELETE = _handle

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _Stub)
    server.calls = []
    server.replies = {}
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01), daemon=True
    )
    thread.start()
    monkeypatch.setenv(api.ENV_API_URL, f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("QUERIA_TOKEN", "qk_testtoken123")
    yield server
    server.shutdown()
    server.server_close()


def _run(argv: list[str]) -> int:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    return exc.value.code


def test_report_share_add_sends_the_handle_and_permission(stub) -> None:
    assert _run(["report", "share", "add", "city/budget", "--user", "bob", "--permission", "write"]) == 0
    assert stub.calls == [
        ("PUT", "/api/reports/city/budget/grants", {"user": "bob", "permission": "write"})
    ]


def test_dataset_share_add_takes_admin(stub) -> None:
    assert _run(["dataset", "share", "add", "alice/estate", "--user", "bob", "--permission", "admin"]) == 0
    assert stub.calls == [
        ("PUT", "/api/datasets/alice/estate/grants", {"user": "bob", "permission": "admin"})
    ]


def test_report_share_add_refuses_admin(stub) -> None:
    assert _run(["report", "share", "add", "city/budget", "--user", "bob", "--permission", "admin"]) == 2
    assert stub.calls == []


def test_dataset_share_list_prints_teams_and_people(stub, capsys) -> None:
    stub.replies[("GET", "/api/datasets/city/budget/grants")] = (
        200,
        {
            "member_access": "restricted",
            "grants": [
                {"permission": "write", "team": {"name": "財政"}, "user": None},
                {"permission": "read", "team": None, "user": {"handle": "bob"}},
            ],
        },
    )
    assert _run(["dataset", "share", "list", "city/budget", "--format", "csv"]) == 0
    out = capsys.readouterr()
    assert out.out.splitlines() == ["kind,name,permission", "team,財政,write", "user,bob,read"]
    assert "restricted" in out.err


def test_share_remove_names_the_team_in_the_query(stub) -> None:
    assert _run(["dataset", "share", "remove", "city/budget", "--team", "財政 班"]) == 0
    method, path, _ = stub.calls[0]
    assert method == "DELETE"
    assert path == "/api/datasets/city/budget/grants?team=%E8%B2%A1%E6%94%BF%20%E7%8F%AD"


def test_share_restrict_and_back(stub) -> None:
    assert _run(["dataset", "share", "restrict", "city/budget"]) == 0
    assert _run(["dataset", "share", "restrict", "city/budget", "--members"]) == 0
    assert [c[2] for c in stub.calls] == [
        {"member_access": "restricted"},
        {"member_access": "members"},
    ]


def test_transfer_asks_first_and_stops_without_a_terminal(stub, capsys) -> None:
    assert _run(["dataset", "transfer", "alice/budget", "city"]) == 1
    assert stub.calls == []
    assert "--yes" in capsys.readouterr().err


def test_transfer_with_yes(stub, capsys) -> None:
    stub.replies[("POST", "/api/datasets/alice/budget/transfer")] = (
        200,
        {"full_name": "city/budget", "previous_full_name": "alice/budget"},
    )
    assert _run(["dataset", "transfer", "alice/budget", "city", "--yes"]) == 0
    assert stub.calls == [("POST", "/api/datasets/alice/budget/transfer", {"owner": "city"})]
    assert "city/budget" in capsys.readouterr().out


def test_transfer_without_admin_scope_says_how_to_get_it(stub, capsys) -> None:
    stub.replies[("POST", "/api/reports/alice/budget/transfer")] = (
        403,
        {"error": {"code": "insufficient_scope", "message": "no"}},
    )
    assert _run(["report", "transfer", "alice/budget", "city", "-y"]) == 1
    assert "queria auth refresh --scopes accounts:admin" in capsys.readouterr().err


def test_share_list_names_a_member_without_a_handle_by_id(stub, capsys) -> None:
    stub.replies[("GET", "/api/reports/city/budget/grants")] = (
        200,
        {"visibility": "private", "grants": [{"permission": "read", "team": None, "user": {"id": "u1", "handle": None}}]},
    )
    assert _run(["report", "share", "list", "city/budget", "--format", "csv"]) == 0
    assert capsys.readouterr().out.splitlines()[1] == "user,u1,read"
