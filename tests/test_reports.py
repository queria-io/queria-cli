from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from queria import api, cli, reports

SOURCE = "---\ntitle: Report\n---\n\n## Hello\n"


class _PagesStub(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self._body()
        self.server.calls.append(("POST", self.path, body))
        owner = body.get("owner", "alice")
        key = f"{owner}/{body['slug']}"
        if key in self.server.reports:
            self._error(409, "report_exists")
            return
        self.server.reports[key] = {"source": body["source"], "visibility": body.get("visibility", "private")}
        self._report(201, key)

    def do_PATCH(self) -> None:
        body = self._body()
        self.server.calls.append(("PATCH", self.path, body))
        key = self.path.removeprefix("/api/reports/")
        if key not in self.server.reports:
            self._error(404, "not_found")
            return
        self.server.reports[key].update(body)
        self._report(200, key)

    def do_PUT(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        data = self.rfile.read(length)
        self.server.calls.append(("PUT", self.path, {"type": self.headers.get("Content-Type"), "data": data}))
        name = self.path.rsplit("/", 1)[1]
        unchanged = self.server.images.get(self.path) == data
        self.server.images[self.path] = data
        self._json(200, {"image": {"name": name, "url": f"/x/{name}", "unchanged": unchanged}})

    def do_GET(self) -> None:
        self.server.calls.append(("GET", self.path, {"auth": self.headers.get("Authorization")}))
        key = self.path.removeprefix("/api/reports/")
        if key not in self.server.reports:
            self._error(404, "not_found")
            return
        self._report(200, key)

    def do_DELETE(self) -> None:
        self.server.calls.append(("DELETE", self.path, {}))
        self.server.reports.pop(self.path.removeprefix("/api/reports/"), None)
        self._json(200, {"ok": True})

    def _report(self, status: int, key: str) -> None:
        row = self.server.reports[key]
        self._json(status, {"report": {"full_name": key, "path": f"/reports/{key}", **row}})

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

    def _error(self, status: int, code: str) -> None:
        self._json(status, {"error": {"code": code, "message": code}})

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def reports_api(monkeypatch: pytest.MonkeyPatch):
    server = HTTPServer(("127.0.0.1", 0), _PagesStub)
    server.reports = {}
    server.images = {}
    server.calls = []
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


def test_slug_comes_from_the_file_or_its_folder() -> None:
    assert reports.slug_from_path(Path("tokyo_report.md")) == "tokyo-report"
    assert reports.slug_from_path(Path("tokyo-report/index.md")) == "tokyo-report"


def test_slug_of_a_bare_index_comes_from_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "tokyo-report"
    folder.mkdir()
    monkeypatch.chdir(folder)
    assert reports.slug_from_path(Path("index.md")) == "tokyo-report"


def test_parse_ref_needs_the_handle() -> None:
    assert reports.parse_ref("alice/report") == ("alice", "report")
    with pytest.raises(api.ApiError, match="<handle>/<slug>"):
        reports.parse_ref("report")
    with pytest.raises(api.ApiError):
        reports.parse_ref("alice/Report")


def test_create_makes_a_page_named_after_the_file(
    reports_api, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "report.md"
    file.write_text(SOURCE, encoding="utf-8")
    assert _run(["report", "create", str(file)]) == 0
    method, path, body = reports_api.calls[0]
    assert (method, path) == ("POST", "/api/reports")
    assert body == {"slug": "report", "source": SOURCE}
    assert capsys.readouterr().out.strip().endswith("/reports/alice/report")


def test_create_in_an_organisation(reports_api, tmp_path: Path) -> None:
    file = tmp_path / "x.md"
    file.write_text(SOURCE, encoding="utf-8")
    argv = ["report", "create", str(file), "--slug", "report", "--owner", "city-org", "--members"]
    assert _run(argv) == 0
    assert reports_api.calls[0][2]["owner"] == "city-org"
    assert reports_api.reports["city-org/report"]["visibility"] == "members"


def test_create_refuses_a_page_that_exists(
    reports_api, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports_api.reports["alice/report"] = {"source": "old", "visibility": "private"}
    file = tmp_path / "report.md"
    file.write_text(SOURCE, encoding="utf-8")
    assert _run(["report", "create", str(file)]) == 1
    assert "report_exists" in capsys.readouterr().err
    assert reports_api.reports["alice/report"]["source"] == "old"


def test_edit_replaces_the_markdown_and_keeps_the_visibility(
    reports_api, tmp_path: Path
) -> None:
    reports_api.reports["alice/report"] = {"source": "old", "visibility": "public"}
    file = tmp_path / "report.md"
    file.write_text(SOURCE, encoding="utf-8")
    assert _run(["report", "edit", "alice/report", str(file)]) == 0
    assert reports_api.calls[0][:2] == ("PATCH", "/api/reports/alice/report")
    assert reports_api.calls[0][2] == {"source": SOURCE}
    assert reports_api.reports["alice/report"]["visibility"] == "public"


def test_edit_can_change_only_the_visibility(reports_api) -> None:
    reports_api.reports["alice/report"] = {"source": SOURCE, "visibility": "private"}
    assert _run(["report", "edit", "alice/report", "--public"]) == 0
    assert reports_api.calls[0][2] == {"visibility": "public"}


def test_edit_needs_something_to_change(reports_api) -> None:
    assert _run(["report", "edit", "alice/report"]) == 1
    assert reports_api.calls == []


def test_view_writes_the_markdown(reports_api, tmp_path: Path) -> None:
    reports_api.reports["alice/report"] = {"source": SOURCE, "visibility": "private"}
    out = tmp_path / "out.md"
    assert _run(["report", "view", "alice/report", "--out", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == SOURCE


def test_view_reads_a_public_page_without_a_token(
    reports_api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("QUERIA_TOKEN")
    monkeypatch.setattr(reports.auth, "resolve_token", lambda _: (None, None))
    reports_api.reports["alice/report"] = {"source": SOURCE, "visibility": "public"}
    assert _run(["report", "view", "alice/report"]) == 0
    assert capsys.readouterr().out == SOURCE
    assert reports_api.calls[-1][2] == {"auth": None}


def test_view_reports_a_file_it_cannot_write(
    reports_api, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reports_api.reports["alice/report"] = {"source": SOURCE, "visibility": "private"}
    out = tmp_path / "missing" / "out.md"
    assert _run(["report", "view", "alice/report", "--out", str(out)]) == 1
    assert "could not write" in capsys.readouterr().err


def test_view_needs_the_handle(reports_api, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(["report", "view", "report"]) == 1
    assert "<handle>/<slug>" in capsys.readouterr().err


def test_delete_asks_for_yes(reports_api) -> None:
    reports_api.reports["alice/report"] = {"source": SOURCE, "visibility": "private"}
    assert _run(["report", "delete", "alice/report"]) == 1
    assert "alice/report" in reports_api.reports
    assert _run(["report", "delete", "alice/report", "--yes"]) == 0
    assert "alice/report" not in reports_api.reports


FIGURE_SOURCE = SOURCE + "\n![Map](map.png)\n\n![Again](./map.png)\n\n![Elsewhere](https://example.com/x.png)\n"


def test_figure_files_are_the_named_images_next_to_the_markdown(tmp_path: Path) -> None:
    (tmp_path / "map.png").write_bytes(b"png")
    source = FIGURE_SOURCE + "![Gone](gone.png)\n"
    assert reports.figure_files(source, tmp_path) == [tmp_path / "map.png"]
    (tmp_path / "og.webp").write_bytes(b"webp")
    assert reports.figure_files(source, tmp_path) == [tmp_path / "og.webp", tmp_path / "map.png"]


def test_edit_uploads_the_figures_before_the_markdown(reports_api, tmp_path: Path) -> None:
    reports_api.reports["queria/report"] = {"source": "old", "visibility": "public"}
    folder = tmp_path / "report"
    folder.mkdir()
    (folder / "index.md").write_text(FIGURE_SOURCE, encoding="utf-8")
    (folder / "map.png").write_bytes(b"png")
    assert _run(["report", "edit", "queria/report", str(folder / "index.md")]) == 0
    assert [c[:2] for c in reports_api.calls] == [
        ("PUT", "/api/reports/queria/report/images/map.png"),
        ("PATCH", "/api/reports/queria/report"),
    ]
    assert reports_api.calls[0][2] == {"type": "application/octet-stream", "data": b"png"}


def test_create_with_figures_needs_the_owner(
    reports_api, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "report.md").write_text(FIGURE_SOURCE, encoding="utf-8")
    (tmp_path / "map.png").write_bytes(b"png")
    assert _run(["report", "create", str(tmp_path / "report.md")]) == 1
    assert "--owner" in capsys.readouterr().err
    assert reports_api.calls == []
    argv = ["report", "create", str(tmp_path / "report.md"), "--owner", "queria", "--public"]
    assert _run(argv) == 0
    assert [c[0] for c in reports_api.calls] == ["PUT", "POST"]
