
from __future__ import annotations

import functools
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from queria import docs
from queria.cli import main

INDEX = """# Queria Docs

> 日本のオープンデータカタログ Queria のドキュメント

## Docs

- [Queria Docs](https://docs.queria.io/): ドキュメント

## リファレンス

- [CLI リファレンス](https://docs.queria.io/reference/cli): 全コマンドとオプション
- [MCP ツール](https://docs.queria.io/reference/mcp-tools): MCP のツール仕様

## English

### Docs

- [Queria Docs](https://docs.queria.io/en): Documentation

### Reference

- [CLI reference](https://docs.queria.io/en/reference/cli): All commands and options
- [MCP tools](https://docs.queria.io/en/reference/mcp-tools): The MCP tool specs

## RSS Feeds

- [Queria Docs — Changelog](https://docs.queria.io/changelog/rss.xml)
"""

PAGES = {
    "/llms.txt": INDEX,
    "/index.md": "---\ntitle: Queria Docs\n---\n\nようこそ。\n",
    "/en.md": "---\ntitle: Queria Docs\n---\n\nWelcome.\n",
    "/reference/cli.md": "---\ntitle: CLI リファレンス\n---\n\n## グローバルオプション\n",
    "/en/reference/cli.md": "---\ntitle: CLI reference\n---\n\n## Global options\n",
}


class _DocsStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.paths.append(self.path)
        body = PAGES.get(self.path)
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/markdown; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def docs_site(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _DocsStub)
    server.paths = []
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    monkeypatch.setenv(
        docs.ENV_DOCS_URL, f"http://127.0.0.1:{server.server_address[1]}"
    )
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    yield server
    server.shutdown()
    server.server_close()


def test_parse_index_reads_names_sections_and_languages() -> None:
    entries = docs.parse_index(INDEX)
    by_key = {(e.name, e.language): e for e in entries}

    ja = by_key[("reference/cli", "ja")]
    assert (ja.section, ja.title, ja.description) == (
        "リファレンス", "CLI リファレンス", "全コマンドとオプション"
    )
    assert by_key[("reference/cli", "en")].section == "Reference"
    assert by_key[("index", "ja")].title == "Queria Docs"
    assert by_key[("index", "en")].description == "Documentation"


def test_parse_index_skips_feeds() -> None:
    names = {e.name for e in docs.parse_index(INDEX)}
    assert not any(name.endswith(".xml") for name in names)
    assert "changelog/rss" not in names


def test_index_filters_by_language(docs_site) -> None:
    english, _ = docs.index("en")
    japanese, _ = docs.index("ja")
    assert [e.name for e in english] == ["index", "reference/cli", "reference/mcp-tools"]
    assert [e.name for e in japanese] == ["index", "reference/cli", "reference/mcp-tools"]
    assert {e.language for e in english} == {"en"}


def test_docs_list_json_is_machine_readable(
    docs_site, capsys: pytest.CaptureFixture
) -> None:
    main(["docs", "list", "--format", "json"])
    records = json.loads(capsys.readouterr().out)
    assert [r["name"] for r in records] == [
        "index", "reference/cli", "reference/mcp-tools"
    ]
    assert records[1]["title"] == "CLI reference"


def test_docs_list_points_at_show_on_stderr(
    docs_site, capsys: pytest.CaptureFixture
) -> None:
    main(["docs", "list", "--format", "json"])
    captured = capsys.readouterr()
    assert "queria docs show" in captured.err
    assert "queria docs show" not in captured.out


def test_docs_show_prints_markdown(docs_site, capsys: pytest.CaptureFixture) -> None:
    main(["docs", "show", "reference/cli"])
    assert "## Global options" in capsys.readouterr().out


def test_docs_show_language_picks_the_path(
    docs_site, capsys: pytest.CaptureFixture
) -> None:
    main(["docs", "show", "reference/cli", "--lang", "ja"])
    assert "## グローバルオプション" in capsys.readouterr().out
    assert "/reference/cli.md" in docs_site.paths


@pytest.mark.parametrize(
    "name",
    [
        "reference/cli",
        "/reference/cli",
        "reference/cli.md",
        "https://docs.queria.io/reference/cli",
        "en/reference/cli",
    ],
)
def test_docs_show_accepts_the_shapes_a_caller_reaches_for(
    docs_site, capsys: pytest.CaptureFixture, name: str
) -> None:
    main(["docs", "show", name])
    assert "## Global options" in capsys.readouterr().out
    assert "/en/en/" not in "".join(docs_site.paths)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["docs", "show", "index"], "Welcome."),
        (["docs", "show", "index", "--lang", "ja"], "ようこそ。"),
    ],
)
def test_docs_show_reads_the_root(
    docs_site, capsys: pytest.CaptureFixture, argv: list[str], expected: str
) -> None:
    main(argv)
    assert expected in capsys.readouterr().out


def test_docs_show_suggests_a_close_name(docs_site) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["docs", "show", "reference/cl"])
    message = str(exit_info.value)
    assert "reference/cli" in message
    assert "queria docs list" in message


def test_docs_show_reports_an_unknown_name_as_json_when_asked(
    docs_site, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUERIA_ERROR_FORMAT", "json")
    with pytest.raises(SystemExit) as exit_info:
        main(["docs", "show", "nothing-like-this"])
    assert exit_info.value.code == 1
    error = json.loads(capsys.readouterr().err)["error"]
    assert error["command"] == "docs"
    assert "nothing-like-this" in error["message"]


def _take_the_site_down(server) -> None:
    server.shutdown()
    server.server_close()


def test_a_page_is_served_from_cache_when_the_site_is_unreachable(
    docs_site, capsys: pytest.CaptureFixture
) -> None:
    main(["docs", "show", "reference/cli"])
    capsys.readouterr()

    _take_the_site_down(docs_site)
    main(["docs", "show", "reference/cli"])

    captured = capsys.readouterr()
    assert "## Global options" in captured.out
    assert "cached" in captured.err


def test_a_page_never_fetched_fails_when_the_site_is_unreachable(
    docs_site,
) -> None:
    _take_the_site_down(docs_site)
    with pytest.raises(SystemExit) as exit_info:
        main(["docs", "show", "reference/cli"])
    assert "could not reach" in str(exit_info.value)


def test_a_missing_page_is_not_a_reason_to_read_the_cache(
    docs_site, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs.page("reference/cli", "en")

    monkeypatch.delitem(PAGES, "/en/reference/cli.md")
    with pytest.raises(docs.DocsNotFound):
        docs.page("reference/cli", "en")


@pytest.mark.network
def test_the_published_index_still_parses() -> None:
    entries, _ = docs.index("en")
    names = {e.name for e in entries}
    assert "reference/cli" in names
    assert all(e.language == "en" for e in entries)
    body, _ = docs.page("reference/cli", "en")
    assert "queria" in body
