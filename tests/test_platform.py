
from __future__ import annotations

import functools
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import api, cli

REPORTS = [
    {"handle": "alice", "full_name": "alice/report", "title": "Report", "visibility": "private", "updated_at": "2026-10-25"},
    {"handle": "acme", "full_name": "acme/survey", "title": "Survey", "visibility": "public", "updated_at": "2026-10-24"},
]
DATASETS = [
    {"handle": "alice", "name": "shops", "visibility": "private"},
    {"handle": "acme", "name": "roads", "visibility": "public"},
]
REPLIES = {
    "/api/datasets": {"datasets": DATASETS},
    "/api/user/features": {"serverSql": True, "ai": False},
}


def _reports_page(query: dict[str, list[str]]) -> dict:
    owner = query.get("owner", [None])[0]
    rows = [r for r in REPORTS if owner is None or r["handle"] == owner]
    start = int(query.get("cursor", ["0"])[0])
    page = {"reports": rows[start : start + 1]}
    return {**page, "next_cursor": str(start + 1)} if start + 1 < len(rows) else page


class _Stub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._reply()

    def do_POST(self) -> None:
        self._reply()

    def do_PATCH(self) -> None:
        self._reply()

    def do_PUT(self) -> None:
        self._reply()

    def do_DELETE(self) -> None:
        self._reply()

    def _reply(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length)) if length else None
        self.server.calls.append((self.command, self.path, body))
        if self.path == "/api/fail":
            self._send(422, {"error": {"code": "report_invalid"}, "findings": [{"path": "slug"}]})
            return
        path, _, query = self.path.partition("?")
        if path == "/api/reports":
            self._send(200, _reports_page(urllib.parse.parse_qs(query)))
            return
        self._send(200, REPLIES.get(self.path, REPLIES.get(path, {"echo": body})))

    def _send(self, status: int, reply: dict) -> None:
        payload = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def queria_io(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _Stub)
    server.calls = []
    threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01), daemon=True
    ).start()
    monkeypatch.setenv(api.ENV_API_URL, f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("QUERIA_TOKEN", "qk_testtoken123")
    yield server
    server.shutdown()
    server.server_close()


def _main(argv: list[str]) -> None:
    try:
        cli.main(argv)
    except SystemExit as exc:
        assert not exc.code


def test_report_list_filters_by_owner(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["report", "list", "--owner", "acme", "--format", "csv"])
    out = capsys.readouterr().out
    assert "acme/survey" in out and "alice/report" not in out


@pytest.mark.parametrize(
    "argv",
    [["page", "list"], ["comment", "list", "alice/report"], ["create", "x"], ["dataset", "view", "x"]],
)
def test_removed_commands_are_refused(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(argv)
    assert exc.value.code == 2


def test_report_open_prints_the_url(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["report", "open", "alice/report", "--no-browser"])
    assert capsys.readouterr().out.strip().endswith("/reports/alice/report")


def test_dataset_list_names_handle_and_dataset(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["dataset", "list", "--format", "csv"])
    out = capsys.readouterr().out
    assert "alice/shops,private" in out and "acme/roads,public" in out


def test_dataset_verbs_reach_the_top_level_commands() -> None:
    args = cli.build_parser().parse_args(["dataset", "delete", "alice/shops", "--yes"])
    assert (args.dataset_command, args.name, args.yes) == ("delete", "alice/shops", True)


def test_plan_lists_each_feature(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["plan", "--format", "csv"])
    assert "serverSql,yes" in capsys.readouterr().out


def test_api_takes_the_path_with_or_without_the_prefix(queria_io) -> None:
    _main(["api", "datasets"])
    _main(["api", "/api/datasets"])
    assert [c[:2] for c in queria_io.calls] == [("GET", "/api/datasets")] * 2


def test_api_fields_make_a_body_and_default_to_post(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["api", "reports/alice/report", "-f", "visibility=public"])
    _main(["api", "-X", "patch", "reports/alice/report", "-f", "visibility=public"])
    assert [c[0] for c in queria_io.calls] == ["POST", "PATCH"]
    assert queria_io.calls[-1][2] == {"visibility": "public"}


def test_api_refuses_a_field_without_a_value(queria_io) -> None:
    with pytest.raises(SystemExit, match="KEY=VALUE"):
        cli.main(["api", "reports", "-f", "visibility"])


def test_api_percent_encodes_the_path(queria_io) -> None:
    _main(["api", "catalog/search?q=人口 推計"])
    assert queria_io.calls[-1][1] == "/api/catalog/search?q=%E4%BA%BA%E5%8F%A3%20%E6%8E%A8%E8%A8%88"


def test_api_get_puts_fields_in_the_query(queria_io) -> None:
    _main(["api", "-X", "GET", "catalog/search?type=table", "-f", "q=人口"])
    assert queria_io.calls[-1] == (
        "GET", "/api/catalog/search?type=table&q=%E4%BA%BA%E5%8F%A3", None
    )


def test_api_refuses_an_input_body_on_get(queria_io, tmp_path) -> None:
    (tmp_path / "body.json").write_text("{}")
    with pytest.raises(SystemExit, match="GET sends no body"):
        cli.main(["api", "-X", "GET", "datasets", "--input", str(tmp_path / "body.json")])
    assert queria_io.calls == []


def test_api_prints_the_error_body(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="report_invalid"):
        cli.main(["api", "fail", "-f", "slug=x"])
    assert json.loads(capsys.readouterr().out)["findings"] == [{"path": "slug"}]


def test_dataset_list_asks_the_server_for_the_owner(queria_io) -> None:
    _main(["dataset", "list", "--owner", "acme"])
    assert queria_io.calls[-1][1] == "/api/datasets?owner=acme"


def test_dataset_list_shared_asks_for_the_datasets_shared_with_you(queria_io) -> None:
    _main(["dataset", "list", "--shared"])
    assert queria_io.calls[-1][1] == "/api/datasets?shared=1"


def test_report_list_follows_the_cursor(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    _main(["report", "list", "--format", "csv"])
    out = capsys.readouterr().out
    assert "alice/report" in out and "acme/survey" in out
    assert [c[1] for c in queria_io.calls] == ["/api/reports", "/api/reports?cursor=1"]


def test_dashboard_create_sends_the_document_and_its_title(
    queria_io, tmp_path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = {"title": "Shops", "blocks": []}
    (tmp_path / "dashboard.json").write_text(json.dumps(doc))
    _main(["dashboard", "create", str(tmp_path / "dashboard.json"), "--owner", "acme", "--members"])
    assert queria_io.calls[-1] == (
        "POST",
        "/api/dashboards",
        {"title": "Shops", "doc": doc, "owner": "acme", "visibility": "members"},
    )


def test_dashboard_create_needs_a_title(queria_io, tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "dashboard.json").write_text("{}")
    with pytest.raises(SystemExit) as exc:
        cli.main(["dashboard", "create", str(tmp_path / "dashboard.json")])
    assert exc.value.code == 1 and "--title" in capsys.readouterr().err
    assert queria_io.calls == []


def test_dashboard_edit_sends_only_what_changes(queria_io) -> None:
    _main(["dashboard", "edit", "d1", "--public"])
    assert queria_io.calls[-1] == ("PATCH", "/api/dashboards/d1", {"visibility": "public"})


def test_dashboard_delete_asks_first_off_a_terminal(queria_io) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["dashboard", "delete", "d1"])
    assert exc.value.code == 1 and queria_io.calls == []
    _main(["dashboard", "delete", "d1", "--yes"])
    assert queria_io.calls[-1][:2] == ("DELETE", "/api/dashboards/d1")


def test_dashboard_view_prints_the_document(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    REPLIES["/api/dashboards/d1"] = {"dashboard": {"id": "d1", "doc": {"title": "Shops"}}}
    try:
        _main(["dashboard", "view", "d1"])
    finally:
        del REPLIES["/api/dashboards/d1"]
    assert json.loads(capsys.readouterr().out) == {"title": "Shops"}


def test_dashboard_view_prints_the_revision_edit_takes(
    queria_io, capsys: pytest.CaptureFixture[str]
) -> None:
    REPLIES["/api/dashboards/d1"] = {
        "dashboard": {"id": "d1", "doc": {"title": "Shops"}, "revision": 3}
    }
    try:
        _main(["dashboard", "view", "d1"])
    finally:
        del REPLIES["/api/dashboards/d1"]
    assert "revision: 3" in capsys.readouterr().err


def test_dataset_issue_create_and_close(queria_io) -> None:
    _main(["dataset", "issue", "create", "acme/roads", "--title", "Old rows", "--body", "2020"])
    assert queria_io.calls[-1] == (
        "POST",
        "/api/datasets/acme/roads/issues",
        {"title": "Old rows", "body": "2020"},
    )
    _main(["dataset", "issue", "comment", "acme/roads", "#2", "--body", "Still old"])
    assert queria_io.calls[-1] == (
        "POST",
        "/api/datasets/acme/roads/issues/2/comments",
        {"body": "Still old"},
    )
    _main(["dataset", "issue", "close", "acme/roads", "2", "--reason", "not_planned"])
    assert queria_io.calls[-1] == (
        "PATCH",
        "/api/datasets/acme/roads/issues/2",
        {"state": "closed", "reason": "not_planned"},
    )
    _main(["dataset", "issue", "reopen", "acme/roads", "2"])
    assert queria_io.calls[-1] == ("PATCH", "/api/datasets/acme/roads/issues/2", {"state": "open"})


def test_dataset_issue_list_asks_for_the_state(queria_io) -> None:
    _main(["dataset", "issue", "list", "acme/roads", "--state", "closed"])
    assert queria_io.calls[-1][:2] == ("GET", "/api/datasets/acme/roads/issues?state=closed&page=1")


def test_dataset_issue_list_follows_the_pages(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    base = "/api/datasets/acme/roads/issues?state=open"
    REPLIES[f"{base}&page=1"] = {"issues": [{"number": 2}], "open": 2}
    REPLIES[f"{base}&page=2"] = {"issues": [{"number": 1}], "open": 2}
    try:
        _main(["dataset", "issue", "list", "acme/roads", "--format", "json"])
    finally:
        del REPLIES[f"{base}&page=1"], REPLIES[f"{base}&page=2"]
    assert [c[1] for c in queria_io.calls[-2:]] == [f"{base}&page=1", f"{base}&page=2"]


def test_dataset_versions_reads_the_history(queria_io) -> None:
    _main(["dataset", "versions", "acme/roads"])
    assert queria_io.calls[-1][:2] == ("GET", "/api/datasets/acme/roads/versions")


def test_dataset_edit_archives(queria_io) -> None:
    _main(["dataset", "edit", "acme/roads", "--archive"])
    assert queria_io.calls[-1][:2] == ("POST", "/api/datasets/acme/roads/archive")
    _main(["dataset", "edit", "acme/roads", "--unarchive"])
    assert queria_io.calls[-1][:2] == ("DELETE", "/api/datasets/acme/roads/archive")


def test_an_id_that_is_not_one_never_reaches_a_url(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["dashboard", "delete", "../reports/alice/report", "--yes"])
    assert exc.value.code == 1 and queria_io.calls == []


def test_dashboard_edit_sends_the_revision(queria_io) -> None:
    _main(["dashboard", "edit", "d1", "--title", "Shops", "--revision", "3"])
    assert queria_io.calls[-1][2] == {"title": "Shops", "revision": "3"}


def test_dataset_versions_of_a_public_dataset_needs_no_token(queria_io, monkeypatch) -> None:
    monkeypatch.delenv("QUERIA_TOKEN")
    _main(["dataset", "versions", "acme/roads"])
    assert queria_io.calls[-1][:2] == ("GET", "/api/datasets/acme/roads/versions")


def test_dataset_edit_changes_one_setting_at_a_time(queria_io, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["dataset", "edit", "acme/roads", "--public", "--archive"])
    assert exc.value.code == 1 and queria_io.calls == []
