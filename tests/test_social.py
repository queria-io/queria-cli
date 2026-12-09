from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import api, cli

COMMENT = {
    "id": "c-1",
    "body": "Nice",
    "created_at": "2026-11-13T00:00:00.000Z",
    "author": {"handle": "bob", "display_name": "Bob"},
    "can_delete": True,
}


class _SocialStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._record({})
        if self.server.reject_tokens and self.headers.get("Authorization"):
            self._json(401, {"error": {"code": "unauthorized", "message": "Invalid token"}})
            return
        replies = {
            "/api/stars": {
                "stars": [
                    {"kind": "dataset", "ref": "queria/e_stat", "title": "e-Stat", "path": "/datasets/queria/e_stat"}
                ]
            },
            "/api/follows": {
                "following": [
                    {"handle": "alice", "display_name": "Alice", "followed_at": "2026-11-13T00:00:00.000Z"}
                ]
            },
            "/api/reports/alice/schools/comments": {"comments": [COMMENT]},
        }
        if self.path in replies:
            self._json(200, replies[self.path])
        else:
            self._json(404, {"error": {"code": "not_found", "message": "Report not found"}})

    def do_PUT(self) -> None:
        body = self._body()
        self._record(body)
        if self.server.forbid:
            self._json(
                403,
                {"error": {"code": "insufficient_scope", "message": "This token does not have the stars:write permission"}},
            )
            return
        if self.path == "/api/stars":
            self._json(200, {**body, "count": 3 if body["starred"] else 2})
        else:
            self._json(200, {"handle": "alice", "following": True, "followers": 5})

    def do_DELETE(self) -> None:
        self._record({})
        if self.path.startswith("/api/comments/"):
            self.send_response(204)
            self.end_headers()
        else:
            self._json(200, {"handle": "alice", "following": False, "followers": 4})

    def _record(self, body: dict) -> None:
        self.server.calls.append((self.command, self.path, body, self.headers.get("Authorization")))

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length)) if length else {}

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
def social_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _SocialStub)
    server.calls = []
    server.forbid = False
    server.reject_tokens = False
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


def test_star_add_and_remove_send_the_wanted_state(social_api, capsys) -> None:
    assert _run(["star", "add", "table", "queria/e_stat/ssds.pop"]) == 0
    assert _run(["star", "remove", "dataset", "queria/e_stat"]) == 0
    assert [(m, p, b) for m, p, b, _ in social_api.calls] == [
        ("PUT", "/api/stars", {"type": "table", "ref": "queria/e_stat/ssds.pop", "starred": True}),
        ("PUT", "/api/stars", {"type": "dataset", "ref": "queria/e_stat", "starred": False}),
    ]
    out = capsys.readouterr().out
    assert "Starred table queria/e_stat/ssds.pop (3 stars)." in out
    assert "Unstarred dataset queria/e_stat (2 stars)." in out


def test_star_list_prints_refs_that_add_takes(social_api, capsys) -> None:
    assert _run(["star", "list", "--format", "json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert row["kind"] == "dataset"
    assert row["ref"] == "queria/e_stat"
    assert row["url"].endswith("/datasets/queria/e_stat")


def test_follow_add_remove_and_list(social_api, capsys) -> None:
    assert _run(["follow", "add", "alice"]) == 0
    assert _run(["follow", "remove", "alice"]) == 0
    assert _run(["follow", "list", "--format", "csv"]) == 0
    assert [(m, p) for m, p, _, _ in social_api.calls] == [
        ("PUT", "/api/follows/alice"),
        ("DELETE", "/api/follows/alice"),
        ("GET", "/api/follows"),
    ]
    out = capsys.readouterr().out
    assert "Following alice (5 followers)." in out
    assert "alice,Alice," in out


def test_follow_checks_the_handle_before_sending(social_api, capsys) -> None:
    assert _run(["follow", "add", "../admin"]) == 1
    assert social_api.calls == []


def test_comment_list_reads_without_a_token(social_api, monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.delenv("QUERIA_TOKEN")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert _run(["report", "comment", "list", "alice/schools", "--format", "json"]) == 0
    [row] = json.loads(capsys.readouterr().out)
    assert social_api.calls[0][3] is None
    assert row == {
        "id": "c-1",
        "author": "bob",
        "created_at": "2026-11-13T00:00:00.000Z",
        "body": "Nice",
        "can_delete": True,
    }


def test_comment_list_of_a_missing_report_fails(social_api, capsys) -> None:
    assert _run(["report", "comment", "list", "alice/missing"]) == 1
    assert "Report not found" in capsys.readouterr().err


def test_comment_delete_asks_first(social_api, capsys) -> None:
    assert _run(["report", "comment", "delete", "c-1"]) == 1
    assert social_api.calls == []
    assert _run(["report", "comment", "delete", "c-1", "--yes"]) == 0
    assert [(m, p) for m, p, _, _ in social_api.calls] == [("DELETE", "/api/comments/c-1")]


def test_map_and_dashboard_from_star_list_are_starred_as_reports(social_api) -> None:
    map_id = "6ec0bd7f-11c0-43da-975e-2a8ad9ebae0b"
    assert _run(["star", "remove", "map", map_id]) == 0
    assert social_api.calls[0][2] == {"type": "report", "ref": map_id, "starred": False}


@pytest.mark.parametrize(
    ("kind", "ref"),
    [
        ("dataset", "queria"),
        ("table", "queria/e_stat"),
        ("table", "queria/e_stat/ssds"),
        ("report", "schools"),
        ("dashboard", "alice/schools"),
    ],
)
def test_star_checks_the_ref_before_sending(social_api, capsys, kind: str, ref: str) -> None:
    assert _run(["star", "add", kind, ref]) == 1
    assert social_api.calls == []
    assert "error:" in capsys.readouterr().err


def test_a_token_without_the_permission_points_to_login(social_api, capsys) -> None:
    social_api.forbid = True
    assert _run(["star", "add", "dataset", "queria/e_stat"]) == 1
    assert "queria login" in capsys.readouterr().err


def test_comment_list_falls_back_to_anonymous_on_a_stale_token(social_api, capsys) -> None:
    social_api.reject_tokens = True
    assert _run(["report", "comment", "list", "alice/schools", "--format", "json"]) == 0
    assert [auth for _, _, _, auth in social_api.calls] == ["Bearer qk_testtoken123", None]
    assert json.loads(capsys.readouterr().out)[0]["id"] == "c-1"
