
from __future__ import annotations

import functools
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from queria import auth, cli, telemetry
from queria.auth import tomllib


@pytest.fixture()
def capture_server():
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            received.append(
                {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "user_agent": self.headers.get("User-Agent"),
                    "body": json.loads(self.rfile.read(length)),
                }
            )
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", received
    server.shutdown()


@pytest.fixture()
def telemetry_env(monkeypatch: pytest.MonkeyPatch, capture_server):
    url, received = capture_server
    monkeypatch.setenv("QUERIA_TELEMETRY_URL", url)
    monkeypatch.delenv("DO_NOT_TRACK", raising=False)
    monkeypatch.delenv("QUERIA_NO_TELEMETRY", raising=False)
    return url, received


def _wait_for(received: list, count: int = 1, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while len(received) < count and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(received) >= count


def test_enabled_by_default(telemetry_env) -> None:
    assert telemetry.enabled() is True


def test_env_opt_outs(monkeypatch: pytest.MonkeyPatch, telemetry_env) -> None:
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    assert telemetry.enabled() is False
    monkeypatch.delenv("DO_NOT_TRACK")
    monkeypatch.setenv("QUERIA_NO_TELEMETRY", "1")
    assert telemetry.enabled() is False


def test_disable_enable_roundtrip(telemetry_env) -> None:
    telemetry.disable()
    assert telemetry.enabled() is False
    with open(auth.config_path(), "rb") as f:
        assert tomllib.load(f)["telemetry"] is False
    telemetry.enable()
    assert telemetry.enabled() is True


def test_track_command_disabled_returns_none(telemetry_env) -> None:
    telemetry.disable()
    assert telemetry.track_command("list", frontend="cli", version="0", success=True) is None


def test_track_command_sends_payload(telemetry_env) -> None:
    _url, received = telemetry_env
    thread = telemetry.track_command(
        "sql", frontend="cli", version="0.4.0", success=True, dataset="zipcode"
    )
    thread.join(timeout=5)
    _wait_for(received)
    event = received[0]
    assert event["path"] == "/"
    assert event["authorization"] is None
    assert event["user_agent"] == "queria-cli/0.4.0"
    body = event["body"]
    assert body["events"] == [
        {
            "name": "cli_command",
            "params": {
                "command": "sql",
                "frontend": "cli",
                "app_version": "0.4.0",
                "success": "true",
                "dataset": "zipcode",
                "agent": telemetry.agent_context(),
            },
        }
    ]

    telemetry.track_command("list", frontend="cli", version="0.4.0", success=False).join(timeout=5)
    _wait_for(received, count=2)
    assert received[1]["body"]["client_id"] == body["client_id"]


def test_token_is_sent_as_bearer_header(telemetry_env) -> None:
    _url, received = telemetry_env
    auth.set_token("qk_telemetry_test")
    telemetry.track_command("list", frontend="cli", version="0", success=True).join(timeout=5)
    _wait_for(received)
    assert received[0]["authorization"] == "Bearer qk_telemetry_test"
    assert "user_id" not in received[0]["body"]


def test_send_fail_silent(monkeypatch: pytest.MonkeyPatch, telemetry_env) -> None:
    monkeypatch.setenv("QUERIA_TELEMETRY_URL", "http://127.0.0.1:1")
    thread = telemetry.track_command("list", frontend="cli", version="0", success=True)
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_show_notice_once(telemetry_env, capsys: pytest.CaptureFixture) -> None:
    telemetry.show_notice_once()
    assert "telemetry" in capsys.readouterr().err
    telemetry.show_notice_once()
    assert capsys.readouterr().err == ""


def test_notice_suppressed_when_disabled(
    monkeypatch: pytest.MonkeyPatch, telemetry_env, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    telemetry.show_notice_once()
    assert capsys.readouterr().err == ""


def test_agent_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CODEX_SANDBOX", raising=False)
    assert telemetry.agent_context() == ""
    monkeypatch.setenv("CLAUDECODE", "1")
    assert telemetry.agent_context() == "claude-code"


def test_cli_command_is_tracked(telemetry_env, queria_api, storage: str) -> None:
    _url, received = telemetry_env
    cli.main(["--storage-url", storage, "list"])
    _wait_for(received)
    params = received[0]["body"]["events"][0]["params"]
    assert params["command"] == "list"
    assert params["frontend"] == "cli"
    assert params["success"] == "true"


def test_cli_telemetry_subcommand(telemetry_env, capsys: pytest.CaptureFixture) -> None:
    cli.main(["telemetry", "disable"])
    assert telemetry.enabled() is False
    cli.main(["telemetry", "status"])
    assert "disabled" in capsys.readouterr().out
    cli.main(["telemetry", "enable"])
    assert telemetry.enabled() is True


@pytest.mark.parametrize(
    ("sql", "local"),
    [
        ("SELECT 1", False),
        ("SELECT * FROM zipcode.main.zipcode WHERE pref = '東京都'", False),
        ("SELECT * FROM 'sales.csv'", True),
        ("SELECT * FROM read_parquet('data/*.parquet')", True),
        ("SELECT * FROM read_csv_auto(?)", True),
        ("SELECT * FROM 'https://example.com/x'", True),
        ("SELECT * FROM '~/x'", True),
        ("SELECT '東京都千代田区' AS 住所, * FROM 'sales.csv'", True),
        ("SELECT 人口, 世帯数, 市区町村 FROM read_csv(?)", True),
    ],
)
def test_reads_local_files(sql: str, local: bool) -> None:
    assert telemetry.reads_local_files(sql) is local


def test_sql_off_until_asked(telemetry_env) -> None:
    assert telemetry.sql_enabled() is False
    assert telemetry.track_sql(
        "SELECT 1", version="0", success=True, error=None, rows=1, duration_ms=3
    ) is None


def test_track_sql_sends_payload(telemetry_env) -> None:
    _url, received = telemetry_env
    telemetry.set_sql(True)
    telemetry.track_sql(
        "SELECT x FROM a.b.c",
        version="0.44.0",
        success=False,
        error="Binder Error: x",
        rows=None,
        duration_ms=12,
        datasets="a",
    ).join(timeout=5)
    _wait_for(received)
    assert received[0]["path"] == "/sql"
    body = received[0]["body"]
    assert body["sql"] == "SELECT x FROM a.b.c"
    assert body["sql_truncated"] is False
    assert body["error"] == "Binder Error: x"
    assert body["success"] is False
    assert body["datasets"] == "a"
    assert body["rows"] is None
    assert body["duration_ms"] == 12


def test_track_sql_skips_local_files_and_opt_out(
    monkeypatch: pytest.MonkeyPatch, telemetry_env
) -> None:
    telemetry.set_sql(True)
    kwargs = dict(version="0", success=True, error=None, rows=1, duration_ms=1)
    assert telemetry.track_sql("SELECT * FROM 'x.csv'", **kwargs) is None
    monkeypatch.setenv("DO_NOT_TRACK", "1")
    assert telemetry.track_sql("SELECT 1", **kwargs) is None


@pytest.fixture()
def terminal(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CODEX_SANDBOX", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)

    def answer(text: str) -> None:
        monkeypatch.setattr("builtins.input", lambda: text)

    return answer


@pytest.mark.parametrize(("answer", "sent"), [("y", True), ("", False), ("no", False)])
def test_ask_sql_once(telemetry_env, terminal, answer: str, sent: bool) -> None:
    terminal(answer)
    telemetry.ask_sql_once()
    assert telemetry.sql_enabled() is sent
    terminal("y")
    telemetry.ask_sql_once()
    assert telemetry.sql_enabled() is sent


def test_ask_sql_not_without_a_person(
    monkeypatch: pytest.MonkeyPatch, telemetry_env, terminal
) -> None:
    terminal("y")
    monkeypatch.setenv("CLAUDECODE", "1")
    telemetry.ask_sql_once()
    assert telemetry.SQL_KEY not in auth.read_config()
    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    telemetry.ask_sql_once()
    assert telemetry.SQL_KEY not in auth.read_config()


@pytest.fixture()
def plain_connect(monkeypatch: pytest.MonkeyPatch) -> None:
    import duckdb

    monkeypatch.setattr(cli.core, "connect", lambda *a, **k: duckdb.connect())


def test_cli_sql_is_logged(telemetry_env, plain_connect) -> None:
    _url, received = telemetry_env
    telemetry.set_sql(True)
    cli.main(["sql", "SELECT 42 AS n"])
    _wait_for(received, count=2)
    log = next(r["body"] for r in received if r["path"] == "/sql")
    assert log["sql"] == "SELECT 42 AS n"
    assert log["success"] is True
    assert log["rows"] == 1


def test_cli_sql_failure_reason_is_logged(telemetry_env, plain_connect) -> None:
    _url, received = telemetry_env
    telemetry.set_sql(True)
    with pytest.raises(SystemExit):
        cli.main(["sql", "SELECT * FROM no_such_table"])
    _wait_for(received, count=2)
    log = next(r["body"] for r in received if r["path"] == "/sql")
    assert log["success"] is False
    assert "no_such_table" in log["error"]


def test_cli_telemetry_sql_flags(telemetry_env, capsys: pytest.CaptureFixture) -> None:
    cli.main(["telemetry", "enable", "--sql"])
    assert telemetry.sql_enabled() is True
    cli.main(["telemetry", "disable", "--sql"])
    assert telemetry.sql_enabled() is False
    assert telemetry.enabled() is True
    cli.main(["telemetry", "status"])
    assert "SQL is not sent" in capsys.readouterr().out


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM "x.csv"',
        "SELECT * FROM read_csv /* c */ ('x')",
        "SELECT * FROM delta_scan('t')",
    ],
)
def test_reads_local_files_after_stripping_comments(sql: str) -> None:
    assert telemetry.reads_local_files(telemetry.strip_comments(sql)) is True


def test_comments_are_not_sent(telemetry_env) -> None:
    _url, received = telemetry_env
    telemetry.set_sql(True)
    telemetry.track_sql(
        "-- /Users/alice/acme.sql\nSELECT '--' /* note */ AS x",
        version="0", success=True, error=None, rows=1, duration_ms=1,
    ).join(timeout=5)
    _wait_for(received)
    assert received[0]["body"]["sql"] == "SELECT '--'   AS x"


def test_disable_turns_sql_off_for_good(telemetry_env) -> None:
    telemetry.set_sql(True)
    telemetry.disable()
    telemetry.enable()
    assert telemetry.sql_enabled() is False


def test_failure_names_no_local_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_failure", "IO Error: cannot open /tmp/a/out.csv")
    assert cli._failure_of(SystemExit(1), "/tmp/a/out.csv") == "IO Error: cannot open <out>"
    assert cli._failure_of(FileNotFoundError("/tmp/a/out.json"), None) == "FileNotFoundError"


def test_comments_are_not_sent_in_the_error(telemetry_env) -> None:
    _url, received = telemetry_env
    telemetry.set_sql(True)
    telemetry.track_sql(
        "SELECT x /* acme */ FROM WHERE",
        version="0",
        success=False,
        error=(
            'Parser Error: syntax error at or near "WHERE"\n\n'
            "LINE 1: SELECT x /* acme */ FROM WHERE\n"
            "                                 ^"
        ),
        rows=None,
        duration_ms=1,
    ).join(timeout=5)
    _wait_for(received)
    assert received[0]["body"]["error"] == 'Parser Error: syntax error at or near "WHERE"'
