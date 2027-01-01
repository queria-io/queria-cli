"""Anonymous, opt-out usage telemetry, and the opt-in SQL log."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import urllib.request
import uuid

import duckdb

from queria import auth

DEFAULT_ENDPOINT = "https://telemetry.queria.io"

_TIMEOUT_SECONDS = 2.0

NOTICE = (
    "queria collects anonymous usage data (command name and version) to "
    "improve the tool. Opt out with `queria telemetry disable` or "
    "DO_NOT_TRACK=1. Details: https://docs.queria.io/telemetry"
)

SQL_QUESTION = (
    "Also send the SQL you run with `queria sql`, and why it failed, to help "
    "improve Queria's data and docs? Results are never sent, nor queries that "
    "read your own files. When you are logged in, it is kept with your "
    "account. Change it later with `queria telemetry enable --sql` or "
    "`disable --sql`. [y/N] "
)

SQL_KEY = "telemetry_sql"

_MAX_SQL_CHARS = 100_000
_MAX_ERROR_CHARS = 10_000

_PATH_LITERAL_RE = re.compile(r"[/\\]|^~|\.[A-Za-z][A-Za-z0-9]{0,7}$")
_FILE_FUNCTIONS = frozenset(
    {
        "read_csv", "read_csv_auto", "read_parquet", "parquet_scan",
        "parquet_metadata", "parquet_schema", "read_json", "read_json_auto",
        "read_json_objects", "read_json_objects_auto", "read_ndjson",
        "read_ndjson_auto", "read_ndjson_objects", "read_text", "read_avro",
        "parquet_file_metadata", "parquet_kv_metadata", "st_readosm",
        "read_blob", "read_xlsx", "sniff_csv", "glob", "st_read",
        "st_read_meta", "iceberg_scan", "iceberg_metadata", "delta_scan",
        "sqlite_scan", "sqlite_attach",
    }
)

_COMMENT_RE = re.compile(
    r"('(?:[^']|'')*'|\"(?:[^\"]|\"\")*\")|--[^\n]*|/\*.*?\*/", re.DOTALL
)

_ERROR_CONTEXT_RE = re.compile(r"\n*LINE \d+:.*", re.DOTALL)

_AGENT_ENV_VARS = {
    "CLAUDECODE": "claude-code",
    "CODEX_SANDBOX": "codex",
}


def _endpoint() -> str:
    return os.environ.get("QUERIA_TELEMETRY_URL", DEFAULT_ENDPOINT)


def enabled() -> bool:
    """Whether telemetry may be sent (not opted out)."""
    if os.environ.get("DO_NOT_TRACK") or os.environ.get("QUERIA_NO_TELEMETRY"):
        return False
    return auth.read_config().get("telemetry", True) is not False


def disable() -> None:
    """Persist the opt-out in the config file."""
    config = auth.read_config()
    config["telemetry"] = False
    config[SQL_KEY] = False
    auth._write_config(config)


def enable() -> None:
    """Remove a persisted opt-out."""
    config = auth.read_config()
    config.pop("telemetry", None)
    auth._write_config(config)


def sql_enabled() -> bool:
    """Whether the SQL log may be sent: telemetry on and the user said yes."""
    return enabled() and auth.read_config().get(SQL_KEY) is True


def set_sql(value: bool) -> None:
    """Persist the answer to the SQL question."""
    config = auth.read_config()
    config[SQL_KEY] = value
    auth._write_config(config)


def ask_sql_once() -> None:
    """Ask once whether to send SQL, when a person is at the terminal."""
    if not enabled() or SQL_KEY in auth.read_config():
        return
    if agent_context() or not (sys.stdin.isatty() and sys.stderr.isatty()):
        return
    print(SQL_QUESTION, end="", file=sys.stderr, flush=True)
    try:
        answer = input()
    except EOFError:
        print(file=sys.stderr)
        return
    except KeyboardInterrupt:
        print(file=sys.stderr)
        answer = ""
    try:
        set_sql(answer.strip().lower() in ("y", "yes"))
    except OSError:
        pass


def strip_comments(sql: str) -> str:
    """``sql`` without its comments, each replaced by a space."""
    return _COMMENT_RE.sub(lambda m: m.group(1) or " ", sql).strip()


def reads_local_files(sql: str) -> bool:
    """Whether ``sql`` names a file or URL; unsure counts as yes."""
    try:
        tokens = duckdb.tokenize(sql)
    except Exception:  # noqa: BLE001
        return True
    # DuckDB counts token positions in bytes.
    raw = sql.encode()
    ends = [start for start, _ in tokens[1:]] + [len(raw)]
    for (start, kind), end in zip(tokens, ends):
        text = raw[start:end].decode(errors="replace").strip()
        quoted = kind == duckdb.token_type.string_const or text.startswith('"')
        if quoted and _PATH_LITERAL_RE.search(text.strip("'\"")):
            return True
        if text.lower().strip('"') in _FILE_FUNCTIONS:
            return True
    return False


def _client_id() -> str:
    config = auth.read_config()
    client_id = config.get("telemetry_id")
    if isinstance(client_id, str) and client_id:
        return client_id
    client_id = uuid.uuid4().hex
    config["telemetry_id"] = client_id
    try:
        auth._write_config(config)
    except OSError:
        pass
    return client_id


def show_notice_once() -> None:
    """Print the first-run notice to stderr (once, tracked in the config)."""
    if not enabled():
        return
    config = auth.read_config()
    if config.get("telemetry_notice_shown") is True:
        return
    config["telemetry_notice_shown"] = True
    try:
        auth._write_config(config)
    except OSError:
        return
    print(NOTICE, file=sys.stderr)


def agent_context() -> str:
    """Name of the agent runtime driving this process, or ``""``."""
    for var, name in _AGENT_ENV_VARS.items():
        if os.environ.get(var):
            return name
    return ""


def track_command(
    command: str,
    *,
    frontend: str,
    version: str,
    success: bool,
    dataset: str = "",
) -> threading.Thread | None:
    """Send one ``cli_command`` event in a background thread."""
    if not enabled():
        return None

    payload = {
        "client_id": _client_id(),
        "events": [
            {
                "name": "cli_command",
                "params": {
                    "command": command,
                    "frontend": frontend,
                    "app_version": version,
                    "success": "true" if success else "false",
                    "dataset": dataset,
                    "agent": agent_context(),
                },
            }
        ],
    }
    token, _ = auth.resolve_token()

    user_agent = f"queria-{frontend}/{version}"

    return _send("/", payload, token, user_agent)


def track_sql(
    sql: str,
    *,
    version: str,
    success: bool,
    error: str | None,
    rows: int | None,
    duration_ms: int,
    datasets: str = "",
) -> threading.Thread | None:
    """Send one ``queria sql`` run to the SQL log, if the user opted in."""
    if not sql_enabled():
        return None
    had_comments = any(m.group(1) is None for m in _COMMENT_RE.finditer(sql))
    sql = strip_comments(sql)
    if reads_local_files(sql):
        return None
    if error is not None and had_comments:
        error = _ERROR_CONTEXT_RE.sub("", error)
    payload = {
        "client_id": _client_id(),
        "sql": sql[:_MAX_SQL_CHARS],
        "sql_truncated": len(sql) > _MAX_SQL_CHARS,
        "datasets": datasets,
        "success": success,
        "error": None if error is None else error[:_MAX_ERROR_CHARS],
        "rows": rows,
        "duration_ms": duration_ms,
        "app_version": version,
        "agent": agent_context(),
    }
    token, _ = auth.resolve_token()
    return _send("/sql", payload, token, f"queria-cli/{version}")


def _send(
    path: str, payload: dict, token: str | None, user_agent: str
) -> threading.Thread:
    url = _endpoint().rstrip("/") + path
    thread = threading.Thread(target=_post, args=(url, payload, token, user_agent))
    thread.start()
    return thread


def _post(url: str, payload: dict, token: str | None, user_agent: str) -> None:
    try:
        headers = {"Content-Type": "application/json", "User-Agent": user_agent}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8", "replace"),
            headers=headers,
        )
        urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS).close()
    except Exception:  # noqa: BLE001
        pass
