"""Command-line interface for exploring Queria's public open data."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import functools
import json
import os
import shutil
import sys
import threading
import time
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn, TextIO
from urllib.parse import quote, urlencode

import duckdb

from queria import (
    api,
    auth,
    catalog,
    core,
    dataset_clone,
    lint,
    dataset_versions,
    docs,
    fdl_v2,
    feedback,
    reports,
    skills,
    status,
    telemetry,
    views,
)

FORMATS = ("table", "csv", "json", "jsonl", "markdown")

OUT_FORMATS = {
    ".csv": "csv",
    ".parquet": "parquet",
    ".json": "json",
    ".jsonl": "jsonl",
}

MIN_COLUMN_WIDTH = 8


ENV_ERROR_FORMAT = "QUERIA_ERROR_FORMAT"

_command: str | None = None
_failure: str | None = None


def fail(message: str, code: int = 1) -> NoReturn:
    """Stop with ``message`` on stderr, in the requested error format."""
    global _failure
    _failure = message
    if os.environ.get(ENV_ERROR_FORMAT) == "json":
        error: dict[str, Any] = {"message": message}
        if _command:
            error["command"] = _command
        print(json.dumps({"error": error}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(code)
    raise SystemExit(message)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text
    )


def _fold_cell(text: str, limit: int) -> list[str]:
    if limit <= 0 or _width(text) <= limit:
        return [text]
    lines: list[str] = []
    current: list[str] = []
    used = 0
    for ch in text:
        char_width = _width(ch)
        if used + char_width > limit:
            chunk = "".join(current)
            cut = chunk.rfind(" ")
            if cut > 0:
                lines.append(chunk[:cut])
                current = list(chunk[cut + 1 :])
                used = _width("".join(current))
            else:
                lines.append(chunk)
                current, used = [], 0
        if not current and lines and ch == " ":
            continue
        current.append(ch)
        used += char_width
    lines.append("".join(current))
    return lines


def _fit_widths(widths: list[int], budget: int) -> list[int]:
    separators = 3 * (len(widths) - 1)
    if sum(widths) + separators <= budget:
        return widths
    available = budget - separators
    if available < MIN_COLUMN_WIDTH * len(widths):
        return [min(w, MIN_COLUMN_WIDTH) for w in widths]
    cap = min(max(widths), available)
    while cap > MIN_COLUMN_WIDTH and sum(min(w, cap) for w in widths) > available:
        cap -= 1
    return [min(w, cap) for w in widths]


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _fold_width(stream: TextIO) -> int | None:
    if os.environ.get("COLUMNS", "").strip():
        return shutil.get_terminal_size().columns
    try:
        if stream.isatty():
            return shutil.get_terminal_size().columns
    except (AttributeError, ValueError):
        pass
    return None


def _print_table(columns: Sequence[str], rows: list[tuple], stream: TextIO) -> None:
    header = [_cell(c) for c in columns]
    text_rows = [[_cell(v) for v in row] for row in rows]
    natural = [_width(c) for c in header]
    for row in text_rows:
        for i, v in enumerate(row):
            natural[i] = max(natural[i], _width(v))
    budget = _fold_width(stream)
    widths = natural if budget is None else _fit_widths(natural, budget)

    def lines(cells: list[str]) -> list[str]:
        """One entry per physical line the row occupies."""
        folded = [_fold_cell(v, w) for v, w in zip(cells, widths)]
        height = max(len(f) for f in folded)
        return [
            " | ".join(
                _pad(f[i] if i < len(f) else "", w)
                for f, w in zip(folded, widths)
            )
            for i in range(height)
        ]

    for text in lines(header):
        print(text, file=stream)
    print("-+-".join("-" * w for w in widths), file=stream)
    for row in text_rows:
        for text in lines(row):
            print(text, file=stream)
    print(f"\n({len(text_rows)} rows)", file=sys.stderr)


def _print_markdown(columns: Sequence[str], rows: list[tuple], stream: TextIO) -> None:
    def cell(value: Any) -> str:
        return _cell(value).replace("|", "\\|")

    print("| " + " | ".join(cell(c) for c in columns) + " |", file=stream)
    print("|" + "|".join(" --- " for _ in columns) + "|", file=stream)
    for row in rows:
        print("| " + " | ".join(cell(v) for v in row) + " |", file=stream)


def _render(
    stream: TextIO, fmt: str, columns: Sequence[str], rows: list[tuple]
) -> None:
    if fmt == "table":
        _print_table(columns, rows, stream)
    elif fmt == "csv":
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)
    elif fmt == "json":
        records = [
            {c: _jsonable(v) for c, v in zip(columns, row)} for row in rows
        ]
        json.dump(records, stream, ensure_ascii=False, indent=2)
        print(file=stream)
    elif fmt == "jsonl":
        for row in rows:
            record = {c: _jsonable(v) for c, v in zip(columns, row)}
            print(json.dumps(record, ensure_ascii=False), file=stream)
    elif fmt == "markdown":
        _print_markdown(columns, rows, stream)


def _out_format(out: str, fmt: str | None) -> str:
    ext = os.path.splitext(out)[1].lower()
    file_fmt = OUT_FORMATS.get(ext)
    if file_fmt is None:
        known = ", ".join(OUT_FORMATS)
        fail(f"--out expects one of {known} (got {out!r})")
    if fmt is not None and fmt != file_fmt:
        fail(
            f"--format {fmt} contradicts --out {out!r}: the extension decides "
            f"the file format, and {ext} writes {file_fmt}. Drop --format, or "
            f"write to a path the requested format matches."
        )
    folder = os.path.dirname(out)
    if folder and not os.path.isdir(folder):
        fail(f"Cannot write {out}: there is no folder {folder}.")
    return file_fmt


def _quoted_path(path: str) -> str:
    return "'" + path.replace("'", "''") + "'"


def _emit_rows(
    columns: Sequence[str],
    rows: list[tuple],
    fmt: str | None,
    out: str | None,
) -> None:
    if not out:
        _render(sys.stdout, fmt or "table", columns, rows)
        return
    file_fmt = _out_format(out, fmt)
    if file_fmt == "parquet":
        import duckdb

        con = duckdb.connect()
        try:
            con.execute(
                f"CREATE TABLE t ({', '.join(f'{c} VARCHAR' for c in columns)})"
            )
            if rows:
                placeholders = ", ".join("?" for _ in columns)
                con.executemany(
                    f"INSERT INTO t VALUES ({placeholders})",
                    [tuple(None if v is None else str(v) for v in row) for row in rows],
                )
            con.execute(f"COPY t TO {_quoted_path(out)} (FORMAT PARQUET)")
        finally:
            con.close()
    else:
        with open(out, "w", encoding="utf-8", newline="") as fh:
            _render(fh, file_fmt, columns, rows)
    print(f"Wrote {out}", file=sys.stderr)


def _readable_column(name: str, type_name: str) -> str | None:
    """A text form for a column type Python cannot print as is, or None."""
    quoted = '"' + name.replace('"', '""') + '"'
    # GEOMETRY, GEOMETRY('OGC:CRS84') and lists of them; a geometry casts to its WKT.
    if type_name.startswith("GEOMETRY") or type_name == "TIMESTAMP WITH TIME ZONE":
        return f"CAST({quoted} AS VARCHAR) AS {quoted}"
    return None


def _readable(rel: duckdb.DuckDBPyRelation) -> duckdb.DuckDBPyRelation:
    """``rel`` with geometries as WKT and zoned timestamps as text."""
    names = list(rel.columns)
    converted = [
        _readable_column(name, str(type_)) for name, type_ in zip(names, rel.types)
    ]
    # DuckDB compares names without regard to case, so `t` and `T` would read one column twice.
    if not any(converted) or len({name.lower() for name in names}) < len(names):
        return rel
    quoted = ['"' + name.replace('"', '""') + '"' for name in names]
    return rel.project(", ".join(c or q for c, q in zip(converted, quoted)))


def _emit(
    conn: core.Connection, sql: str, fmt: str | None, out: str | None
) -> int | None:
    if out:
        file_fmt = _out_format(out, fmt)
        if file_fmt in ("csv", "parquet"):
            copy_fmt = "PARQUET" if file_fmt == "parquet" else "CSV, HEADER"
            # The newline ends a `--` comment before the closing parenthesis.
            body = f"({core.without_terminator(sql)}\n)"
            with status.waiting("Running the query"):
                conn.execute(f"COPY {body} TO {_quoted_path(out)} (FORMAT {copy_fmt})")
            if core.reads_catalog_views(sql):
                probe = conn.sql(f"SELECT 1 FROM {body} LIMIT 1").fetchall()
                _note_empty_catalog_view(sql, probe)
            print(f"Wrote {out}", file=sys.stderr)
            return None
        else:
            with status.waiting("Running the query"):
                rel = _readable(conn.sql(sql))
                rows = rel.fetchall()
            with open(out, "w", encoding="utf-8", newline="") as fh:
                _render(fh, file_fmt, rel.columns, rows)
            _note_empty_catalog_view(sql, rows)
        print(f"Wrote {out}", file=sys.stderr)
        return len(rows)

    with status.waiting("Running the query"):
        rel = _readable(conn.sql(sql))
        rows = rel.fetchall()
    _render(sys.stdout, fmt or "table", rel.columns, rows)
    _note_empty_catalog_view(sql, rows)
    return len(rows)


def _note_empty_catalog_view(sql: str, rows: list[tuple]) -> None:
    if not rows and core.reads_catalog_views(sql):
        print(
            f"{core.CATALOG_VIEW_NOTE} To see which datasets exist, run "
            "`queria list`; for a dataset's tables, "
            "`queria schema <dataset>`; for its columns, "
            "`queria columns <dataset>`.",
            file=sys.stderr,
        )


def _read_sql(query: str | None, path: str | None) -> str:
    if path is not None:
        sql = _read_sql_file(path)
    elif query == "-":
        sql = sys.stdin.read()
    elif query is not None:
        sql = query
    else:
        fail(
            "No query given. Pass it as an argument, with -f PATH, "
            "or as - to read it from stdin."
        )
    if not sql.strip():
        fail("The query is empty.")
    return sql


def _read_sql_file(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"Cannot read {path}: {exc.strerror or exc}")
    except UnicodeDecodeError:
        fail(f"Cannot read {path}: the file is not valid UTF-8.")


def _add_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--format",
        choices=FORMATS,
        help="stdout format (default: table; with --out the extension decides)",
    )
    parser.add_argument(
        "--out",
        help="write the result to a .csv, .parquet, .json or .jsonl file",
    )


class _VersionAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(f"queria {core.version()}")
        print(
            "Run `queria docs list` to see the documentation for this version.",
            file=sys.stderr,
        )
        parser.exit()


def _add_dataset_write_parsers(sub: Any) -> None:
    p_create = sub.add_parser("create", help="create one of your own datasets")
    p_create.add_argument("name")
    p_create.add_argument(
        "--owner",
        help="the account to create it in (default: your own)",
    )
    visibility = p_create.add_mutually_exclusive_group()
    visibility.add_argument("--public", action="store_true", help="anyone can read it")
    visibility.add_argument(
        "--private",
        action="store_true",
        help="only you can read it (the default)",
    )

    p_edit = sub.add_parser("edit", help="change one of your datasets' settings")
    p_edit.add_argument(
        "name",
        metavar="name|handle/name",
        help=(
            "the dataset to change. Use handle/name when the same name exists "
            "in more than one of your accounts."
        ),
    )
    visibility = p_edit.add_mutually_exclusive_group()
    visibility.add_argument(
        "--public", dest="visibility", action="store_const", const="public",
        help="anyone can read it",
    )
    visibility.add_argument(
        "--private", dest="visibility", action="store_const", const="private",
        help="only you can read it",
    )
    archive = p_edit.add_mutually_exclusive_group()
    archive.add_argument(
        "--archive",
        dest="archive",
        action="store_const",
        const=True,
        help=(
            "mark it as no longer updated: pushes are refused, it stays readable "
            "and leaves search unless you search with archived:true (admins only)"
        ),
    )
    archive.add_argument(
        "--unarchive",
        dest="archive",
        action="store_const",
        const=False,
        help="accept pushes again and list it in search (admins only)",
    )

    p_delete = sub.add_parser("delete", help="delete one of your datasets")
    p_delete.add_argument(
        "name",
        metavar="name|handle/name",
        help=(
            "the dataset to delete. Use handle/name to carry on a delete that "
            "stopped partway: a deleted dataset is no longer listed"
        ),
    )
    p_delete.add_argument(
        "--yes", "-y", action="store_true", help="do not ask for confirmation"
    )


def _add_dataset_parser(sub: Any) -> None:
    p_dataset = sub.add_parser(
        "dataset", help="list, create, edit, clone, lint or delete datasets"
    )
    dataset_sub = p_dataset.add_subparsers(dest="dataset_command", required=True)
    p_list = dataset_sub.add_parser(
        "list", help="list the datasets of your accounts, private ones included"
    )
    list_scope = p_list.add_mutually_exclusive_group()
    list_scope.add_argument("--owner", help="only this account's datasets")
    list_scope.add_argument(
        "--shared",
        action="store_true",
        help="datasets other accounts shared with you",
    )
    _add_output_args(p_list)
    _add_dataset_write_parsers(dataset_sub)
    dataset_versions.add_parsers(dataset_sub)
    dataset_clone.add_parser(dataset_sub)
    lint.add_parser(dataset_sub)
    from queria import sharing

    sharing.add_parsers(dataset_sub, "dataset")


def _add_platform_parsers(sub: Any) -> None:
    p_plan = sub.add_parser("plan", help="show which plan features you can use")
    _add_output_args(p_plan)

    p_api = sub.add_parser(
        "api",
        help="call a queria.io API endpoint and print the JSON (like `gh api`)",
        description=(
            "Calls https://queria.io/api/<path> with your token. "
            "`queria api reports` lists your reports; "
            "`queria api -X PATCH reports/alice/report -f visibility=public` "
            "changes one."
        ),
    )
    p_api.add_argument("path", help="the endpoint, with or without the /api/ prefix")
    p_api.add_argument(
        "-X", "--method", help="HTTP method (default: GET, or POST with fields)"
    )
    p_api.add_argument(
        "-f",
        "--field",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="add a string field to the JSON body",
    )
    p_api.add_argument(
        "--input", metavar="FILE", help="the JSON body from a file, or - for stdin"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="queria",
        description=(
            "Explore Japanese open data on Queria (data.queria.io), "
            "and create and manage your own datasets."
        ),
        epilog=(
            "documentation:\n"
            "  queria docs list          every page, with the name `docs show` takes\n"
            "  queria docs show <name>   one page as Markdown\n"
            "  https://docs.queria.io/   the same pages in a browser\n"
            "\n"
            "`queria login` opens a browser and waits for a person; it cannot "
            "finish\n"
            "unattended. Agents should ask the user to run it, or pass a token "
            "via\n"
            "QUERIA_TOKEN."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version",
        action=_VersionAction,
        nargs=0,
        help="show the version and exit",
    )
    parser.add_argument(
        "--storage-url",
        dest="storage",
        default=core.DEFAULT_STORAGE,
        help=f"catalog base URL (default: {core.DEFAULT_STORAGE})",
    )
    parser.add_argument(
        "--token",
        help="API token (overrides QUERIA_TOKEN and the config file)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list available datasets")
    _add_output_args(p_list)

    p_search = sub.add_parser(
        "search",
        help="search datasets, tables and columns",
        description="Search the catalog. Every option is a condition of the "
        "search box on queria.io under the same name (--col is col:), and all "
        "of them are sent as one JSON object; --json sends that object as is.",
    )
    p_search.add_argument(
        "words", nargs="*", help="words that must all appear somewhere"
    )
    for name, metavar, text in _SEARCH_LISTS:
        p_search.add_argument(
            f"--{name}", action="append", metavar=metavar, help=text
        )
    p_search.add_argument(
        "--has",
        action="append",
        choices=["location"],
        help="location: keep tables with a GEOMETRY column or a lat/lng pair",
    )
    p_search.add_argument(
        "--no",
        action="append",
        choices=["license"],
        help="license: keep tables that state no license",
    )
    p_search.add_argument(
        "--area", metavar="CODE", help="keep tables covering this 5/6-digit area code"
    )
    p_search.add_argument(
        "--year", type=int, metavar="YYYY", help="keep tables whose period holds this year"
    )
    p_search.add_argument(
        "--rows",
        type=_int_range,
        metavar="MIN..MAX",
        help="row count, both ends included (1000.., ..5000, 100..5000)",
    )
    p_search.add_argument(
        "--stars", type=_int_range, metavar="MIN..MAX", help="the dataset's stars"
    )
    p_search.add_argument(
        "--created",
        type=_date_range,
        metavar="FROM..TO",
        help="the day the dataset was created (2026-01-01..)",
    )
    p_search.add_argument(
        "--archived", action="store_const", const=True, help="archived datasets only"
    )
    p_search.add_argument(
        "--json",
        metavar="JSON",
        help="the conditions as one JSON object, sent as is ('-' reads stdin); "
        "replaces the words and the options above",
    )
    p_search.add_argument(
        "--type",
        choices=catalog.SEARCH_TYPES,
        help="return only datasets, tables or columns (default: all)",
    )
    p_search.add_argument(
        "--limit", type=int, default=50, help="max results (default: 50)"
    )
    _add_output_args(p_search)

    p_info = sub.add_parser(
        "info", help="show a dataset's metadata (license, source, schemas)"
    )
    p_info.add_argument("dataset")
    _add_output_args(p_info)

    p_schema = sub.add_parser(
        "schema", help="list a dataset's tables (every dataset's when omitted)"
    )
    p_schema.add_argument("dataset", nargs="?")
    p_schema.add_argument(
        "table",
        nargs="*",
        metavar="[schema] table",
        help="show only this table, with its description; "
        "a schema before it narrows to the table in that schema",
    )
    _add_output_args(p_schema)

    p_columns = sub.add_parser("columns", help="list a dataset's columns")
    p_columns.add_argument("dataset")
    p_columns.add_argument(
        "table",
        nargs="*",
        metavar="[schema] table",
        help="filter to one table, and show each column's range and values; "
        "a schema before it narrows to the table in that schema, the way "
        "`queria schema` lists them",
    )
    _add_output_args(p_columns)

    p_summarize = sub.add_parser(
        "summarize",
        help="show per-column statistics for a table (scans the whole table)",
    )
    p_summarize.add_argument(
        "table", help="<dataset>.<schema>.<table> (schema defaults to main)"
    )
    _add_output_args(p_summarize)

    p_sql = sub.add_parser("sql", help="run a read-only SQL query")
    p_sql_source = p_sql.add_mutually_exclusive_group()
    p_sql_source.add_argument(
        "query", nargs="?", help="the SQL to run, or - to read it from stdin"
    )
    p_sql_source.add_argument(
        "-f",
        "--file",
        metavar="PATH",
        help="read the SQL from a file (- for stdin)",
    )
    p_sql.add_argument(
        "--datasets",
        help=(
            "comma-separated datasets to pre-attach (usually auto-detected). "
            "'alice/sales as a' names one something else in SQL, so two "
            "datasets of the same name can be read together. "
            "'alice/sales@<version ID or tag>' reads an earlier version "
            "(`queria dataset versions` lists them)"
        ),
    )
    p_sql.add_argument(
        "--timeout",
        type=_positive_seconds,
        metavar="SECONDS",
        help="stop the query when it has run this long",
    )
    _add_output_args(p_sql)

    p_login = sub.add_parser(
        "login",
        help="log in via the browser and save an API token (needs a terminal)",
        description=(
            "Open the browser, wait for the approval, and save the token. "
            "This needs a person at an interactive terminal and cannot finish "
            "unattended; it refuses to start when stdin is not a terminal "
            "rather than blocking. To supply a token without it, create one "
            "at https://queria.io/profile/api-keys and pass it as "
            "QUERIA_TOKEN or save it with `queria auth set-token`."
        ),
    )
    p_login.add_argument(
        "--no-browser",
        action="store_true",
        help="print the approval URL and paste the code manually (for SSH etc.)",
    )

    sub.add_parser("logout", help="remove the saved API token")

    p_auth = sub.add_parser(
        "auth", help="manage the API token (raises the rate limit)"
    )
    auth_sub = p_auth.add_subparsers(dest="auth_command", required=True)
    p_set = auth_sub.add_parser("set-token", help="save a token to the config file")
    p_set.add_argument("value", metavar="token", help="API token to save")
    auth_sub.add_parser(
        "status", help="show whether a token is configured and where it comes from"
    )
    auth_sub.add_parser(
        "clear", help="remove the saved tokens (including the admin token) from the config file"
    )
    p_refresh = auth_sub.add_parser(
        "refresh",
        help="get a short-lived token with an extra scope (needs a terminal)",
        description=(
            "Approve an extra scope in the browser and save a token that has "
            "only that scope. `accounts:admin` lets `transfer` move a "
            "dataset or report to another owner; the token expires in 1 hour and is kept next to "
            "the token from `queria login`."
        ),
    )
    p_refresh.add_argument(
        "--scopes",
        required=True,
        choices=auth.SCOPES,
        help="scope to request",
    )
    p_refresh.add_argument(
        "--no-browser",
        action="store_true",
        help="print the approval URL and paste the code manually (for SSH etc.)",
    )
    p_fdl_credential = auth_sub.add_parser(
        "fdl-credential",
        help="answer fdl's credential helper (for fdl, not people)",
    )
    p_fdl_credential.add_argument("operation", help="get (others do nothing)")

    _add_dataset_parser(sub)
    fdl_v2.add_parser(sub)
    reports.add_parser(sub)
    views.add_parsers(sub)
    _add_platform_parsers(sub)

    p_docs = sub.add_parser(
        "docs",
        help="read the documentation from docs.queria.io",
        description=(
            "Read the documentation without leaving the terminal. "
            "`docs list` names every page, `docs show <name>` prints one."
        ),
    )
    docs_sub = p_docs.add_subparsers(dest="docs_command", required=True)
    p_docs_list = docs_sub.add_parser(
        "list",
        help="list every documentation page",
        description=(
            "List every documentation page, with the name `docs show` takes. "
            "Use --format json to read this from a program."
        ),
    )
    p_docs_list.add_argument(
        "--lang",
        choices=docs.LANGUAGES,
        default=docs.DEFAULT_LANGUAGE,
        help=f"page language (default: {docs.DEFAULT_LANGUAGE})",
    )
    _add_output_args(p_docs_list)
    p_docs_show = docs_sub.add_parser(
        "show",
        help="print one documentation page as Markdown",
        description=(
            "Print one page as Markdown. The name is the page's path on "
            "docs.queria.io, such as `reference/cli`; a full URL or a "
            "trailing `.md` is accepted too."
        ),
    )
    p_docs_show.add_argument(
        "name", help="page name from `queria docs list` (e.g. reference/cli)"
    )
    p_docs_show.add_argument(
        "--lang",
        choices=docs.LANGUAGES,
        default=docs.DEFAULT_LANGUAGE,
        help=f"page language (default: {docs.DEFAULT_LANGUAGE})",
    )

    p_skills = sub.add_parser(
        "skills",
        help="install Queria's agent skills where your coding agent reads them",
        description=(
            "Install the agent skills that ship with this version of queria, "
            "for using the CLI. `skills list` names them, "
            "`skills show <name>` prints one, `skills install` writes them "
            "into this project."
        ),
    )
    skills_sub = p_skills.add_subparsers(dest="skills_command", required=True)
    p_skills_list = skills_sub.add_parser(
        "list",
        help="list the skills that ship with queria",
        description=(
            "List every published skill, with the name `skills install` and "
            "`skills show` take."
        ),
    )
    _add_output_args(p_skills_list)
    p_skills_show = skills_sub.add_parser(
        "show",
        help="print one skill's SKILL.md",
        description=(
            "Print a skill's SKILL.md without installing it, for reading it "
            "or for handing it to an agent that has nowhere to write."
        ),
    )
    p_skills_show.add_argument("name", help="skill name from `queria skills list`")
    p_skills_install = skills_sub.add_parser(
        "install",
        help="write the skills where your coding agent reads them",
        description=(
            "Write the skills into this project, or into your home directory "
            "with --global. Without --agent they go to .agents/skills, which "
            "Codex, Cursor, OpenCode, Gemini CLI and GitHub Copilot all read, "
            "and additionally to .claude/skills wherever Claude Code is set "
            "up, because it reads only its own directory. Restart your agent "
            "afterwards so it picks them up."
        ),
    )
    p_skills_install.add_argument(
        "name",
        nargs="*",
        help="skills to install (default: every published skill)",
    )
    p_skills_install.add_argument(
        "-a",
        "--agent",
        action="append",
        choices=skills.AGENT_NAMES,
        metavar="AGENT",
        help=(
            "agent to install for, repeatable "
            f"({', '.join(skills.AGENT_NAMES)})"
        ),
    )
    p_skills_install.add_argument(
        "-g",
        "--global",
        dest="global_scope",
        action="store_true",
        help="install for every project on this machine, not just this one",
    )
    p_skills_install.add_argument(
        "--dir",
        type=Path,
        help="write into this directory instead of an agent's",
    )
    p_skills_install.add_argument(
        "--force",
        action="store_true",
        help="replace a skill directory whose contents differ from the published one",
    )
    _add_output_args(p_skills_install)

    p_telemetry = sub.add_parser(
        "telemetry", help="manage anonymous usage telemetry (opt-out)"
    )
    telemetry_sub = p_telemetry.add_subparsers(dest="telemetry_command", required=True)
    p_telemetry_enable = telemetry_sub.add_parser("enable", help="re-enable telemetry")
    p_telemetry_enable.add_argument(
        "--sql",
        action="store_true",
        help="also send the SQL `queria sql` runs and why it failed (opt-in)",
    )
    p_telemetry_disable = telemetry_sub.add_parser("disable", help="opt out of telemetry")
    p_telemetry_disable.add_argument(
        "--sql",
        action="store_true",
        help="stop sending SQL only, and keep the usage data",
    )
    telemetry_sub.add_parser("status", help="show whether telemetry is enabled")

    p_feedback = sub.add_parser(
        "feedback", help="send a request or a problem report to Queria"
    )
    feedback_sub = p_feedback.add_subparsers(dest="feedback_command", required=True)
    p_send = feedback_sub.add_parser("send", help="send feedback (asks to confirm)")
    p_send.add_argument("message", help="what you want to tell us")
    p_send.add_argument(
        "--kind",
        choices=feedback.KINDS,
        default=feedback.DEFAULT_KIND,
        help=f"what kind of report this is (default: {feedback.DEFAULT_KIND})",
    )
    p_send.add_argument("--dataset", default="", help="dataset the report is about")
    p_send.add_argument(
        "-y", "--yes", action="store_true", help="skip the confirmation prompt"
    )
    feedback_sub.add_parser("status", help="show the current feedback settings")

    return parser


def _register_fdl_helper(storage: str) -> None:
    from queria import fdl_credential

    try:
        outcome = fdl_credential.register(storage)
    except (OSError, ValueError) as exc:
        print(f"Could not register queria as fdl's credential helper: {exc}", file=sys.stderr)
        return
    if outcome == "added":
        print(f"fdl now asks queria for the token of {storage} ({fdl_credential.config_path()}).")
    elif outcome == "kept":
        print(
            f"{fdl_credential.config_path()} already sets another credential helper "
            f"for {storage}; it is left as it is."
        )


def _run_auth(args: argparse.Namespace) -> None:
    if args.auth_command == "set-token":
        try:
            path = auth.set_token(args.value)
        except ValueError as exc:
            fail(str(exc))
        print(f"Token saved to {path}")
    elif args.auth_command == "status":
        token, source = auth.resolve_token(args.token)
        if token is None and source == "env":
            print(
                f"Anonymous: {auth.ENV_VAR} is set to an empty value, so the "
                f"config file ({auth.config_path()}) is ignored. Unset "
                f"{auth.ENV_VAR} to use a saved token again."
            )
        elif token is None:
            print(
                "No token configured. Set one with `queria auth set-token "
                f"<token>` or the {auth.ENV_VAR} environment variable."
            )
        else:
            print(f"Token: {token[:6]}... (source: {source})")
        admin, expires = auth.admin_token()
        if expires is not None:
            when = expires.isoformat(timespec="minutes")
            print(
                f"Organization admin token: {admin[:6]}... (expires {when})"
                if admin is not None
                else f"Organization admin token: expired at {when}"
            )
    elif args.auth_command == "refresh":
        from queria import login

        login.run(no_browser=args.no_browser, scopes=(args.scopes,))
    elif args.auth_command == "clear":
        if auth.clear_token():
            print(f"Token removed from {auth.config_path()}")
        else:
            print(f"No token in {auth.config_path()}")


def _cached_note(cached_at: float | None, source: str) -> None:
    if cached_at is None:
        return
    when = dt.datetime.fromtimestamp(cached_at).strftime("%Y-%m-%d %H:%M")
    print(
        f"{source} could not be reached; using the copy cached at {when}.",
        file=sys.stderr,
    )


def _run_docs(args: argparse.Namespace) -> None:
    if args.docs_command == "list":
        entries, cached_at = docs.index(args.lang)
        _cached_note(cached_at, docs.base_url())
        _emit_rows(
            docs.INDEX_COLUMNS,
            [(e.name, e.section, e.title, e.description) for e in entries],
            args.format,
            args.out,
        )
        print(
            "Run `queria docs show <name>` for the full page.", file=sys.stderr
        )
        return

    try:
        body, cached_at = docs.page(args.name, args.lang)
    except docs.DocsNotFound:
        try:
            entries, _ = docs.index(args.lang)
            names = [e.name for e in entries]
        except docs.DocsError:
            names = []
        fail(docs.not_found_message(args.name, names))
    _cached_note(cached_at, docs.base_url())
    sys.stdout.write(body if body.endswith("\n") else body + "\n")


def _run_skills(args: argparse.Namespace) -> None:
    published = skills.load()

    if args.skills_command == "list":
        _emit_rows(
            skills.LIST_COLUMNS,
            [(skill.name, skill.description) for skill in published.values()],
            args.format,
            args.out,
        )
        print(
            "Run `queria skills install` to write them where your agent "
            "reads them.",
            file=sys.stderr,
        )
        return

    if args.skills_command == "show":
        skill = published.get(args.name)
        if skill is None:
            fail(skills.not_found_message(args.name, list(published)))
        body = skill.files["SKILL.md"].decode("utf-8")
        sys.stdout.write(body if body.endswith("\n") else body + "\n")
        return

    _run_skills_install(args, published)


def _run_skills_install(
    args: argparse.Namespace, published: dict[str, skills.Skill]
) -> None:
    chosen = args.name or list(published)
    for name in chosen:
        if name not in published:
            fail(skills.not_found_message(name, list(published)))

    root = skills.project_root()
    home = Path.home()
    if args.dir is not None:
        if args.agent or args.global_scope:
            fail("--dir already says where to write; drop --agent and --global.")
        targets = [skills.Target("--dir", args.dir)]
    else:
        agents = (
            [skills.agent_named(name) for name in args.agent]
            if args.agent
            else skills.default_agents(root, home)
        )
        targets = skills.targets_for(
            agents, global_scope=args.global_scope, root=root, home=home
        )

    rows = []
    for target in targets:
        for name in chosen:
            status = skills.install(published[name], target.path, force=args.force)
            rows.append(
                (name, target.agent, str(target.path / name), status)
            )
    _emit_rows(skills.INSTALL_COLUMNS, rows, args.format, args.out)

    if any(row[3] in (skills.STATUS_INSTALLED, skills.STATUS_UPDATED) for row in rows):
        print(
            "Restart your agent, or start a new session, so it reads them.",
            file=sys.stderr,
        )
        if args.dir is None and not args.global_scope:
            print(
                "These belong to this project. Commit them to share with "
                "everyone who works here, or re-run with --global to install "
                "them for every project on this machine.",
                file=sys.stderr,
            )

    symlinked = [row[2] for row in rows if row[3] == skills.STATUS_SYMLINK]
    if symlinked:
        fail(
            f"{symlinked[0]} is a symlink, so another tool -- `npx skills` "
            "installs this way -- manages what it points at. Update it there, "
            "or pass --dir to write somewhere else."
        )
    occupied = [row[2] for row in rows if row[3] == skills.STATUS_OCCUPIED]
    if occupied:
        fail(
            f"{occupied[0]} holds something that is not a skill: there is no "
            "SKILL.md in it. Move it aside first -- --force replaces a skill, "
            "it does not clear whatever is in the way."
        )
    blocked = [row[2] for row in rows if row[3] == skills.STATUS_BLOCKED]
    if blocked:
        fail(
            f"{blocked[0]} already holds something else, which may be your "
            "own edits. Re-run with --force to replace it."
        )


def _run_telemetry(args: argparse.Namespace) -> None:
    if args.telemetry_command == "enable":
        telemetry.enable()
        if args.sql:
            telemetry.set_sql(True)
            print("Telemetry enabled, with the SQL you run.")
        else:
            print("Telemetry enabled.")
    elif args.telemetry_command == "disable":
        if args.sql:
            telemetry.set_sql(False)
            print(f"SQL is no longer sent (saved to {auth.config_path()}).")
        else:
            telemetry.disable()
            print(f"Telemetry disabled (saved to {auth.config_path()}).")
    elif args.telemetry_command == "status":
        state = "enabled" if telemetry.enabled() else "disabled"
        sql = "sent" if telemetry.sql_enabled() else "not sent"
        print(
            f"Telemetry is {state}; SQL is {sql}. "
            "Details: https://docs.queria.io/telemetry"
        )


_FEEDBACK_NOTICE = (
    "This sends the text below to Queria so we can act on it. Do not include "
    "credentials, personal data or query results.\n"
    f"Privacy policy: {feedback.PRIVACY_URL}"
)


_YES_ANSWERS = ("", "y", "yes")
_NO_ANSWERS = ("n", "no")
_MAX_CONFIRM_ATTEMPTS = 3


def _confirm_send() -> bool:
    for _ in range(_MAX_CONFIRM_ATTEMPTS):
        print("Send this? [Y/n] ", end="", file=sys.stderr, flush=True)
        try:
            raw = input()
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return False
        answer = "".join(c for c in raw if c.isprintable()).strip().lower()
        if answer in _YES_ANSWERS:
            return True
        if answer in _NO_ANSWERS:
            return False
        print(f"Please answer y or n (got {answer!r}).", file=sys.stderr)
    return False


def _run_feedback_send(args: argparse.Namespace) -> None:
    refusal = feedback.scrub_check(args.message)
    if refusal:
        fail(f"not sending: {refusal}")

    payload = feedback.build_payload(
        args.kind,
        args.message,
        submitted_via="human",
        frontend="cli",
        version=core.version(),
        dataset=args.dataset,
    )

    print(_FEEDBACK_NOTICE, file=sys.stderr)
    print(feedback.preview(payload), file=sys.stderr)

    if not args.yes:
        if not sys.stdin.isatty():
            fail(
                "not sending: stdin is not a terminal, so the confirmation "
                "cannot be answered. Re-run with --yes if you have already "
                "checked the text above."
            )
        if not _confirm_send():
            print("Not sent.", file=sys.stderr)
            return

    try:
        feedback_id = feedback.submit(payload)
    except feedback.FeedbackError as exc:
        fail(f"could not send: {exc}")
    print(f"Sent. Thank you.{f' (id: {feedback_id})' if feedback_id else ''}")


def _run_feedback(args: argparse.Namespace) -> None:
    if args.feedback_command == "send":
        _run_feedback_send(args)
    elif args.feedback_command == "status":
        print(f"Client id: {telemetry._client_id()}")
        print(
            "Feedback is only ever sent when you ask for it, and is separate "
            "from usage telemetry"
            + (" (which is currently disabled)." if not telemetry.enabled() else ".")
        )
        print(f"Privacy policy: {feedback.PRIVACY_URL}")


CATALOG_COMMANDS = frozenset({"list", "search", "info", "schema", "columns"})


def _catalog_names(token: str | None) -> list[str]:
    try:
        rows = catalog.Client(token).list_datasets(limit=catalog.PAGE_SIZE)
    except Exception:
        return []
    return [str(row.get("name")) for row in rows]


def _table_argument(
    args: argparse.Namespace, name: str, rest: list[str], declaration: dict[str, Any]
) -> tuple[str | None, str | None]:
    """The schema and table named after the dataset, dotted or spaced."""
    names = list(args.table)
    if len(names) == 2 and not rest:
        rest, names = names, []
    if len(names) > 1:
        raise catalog.CatalogError(
            f"expected `queria {args.command} <dataset> [<schema>] [<table>]`"
            f" (got {' '.join([args.dataset, *names])!r})"
        )
    schema, dotted_table = _qualified_name(name, rest, declaration)
    table = names[0] if names else None
    if table and dotted_table and table != dotted_table:
        raise catalog.CatalogError(
            f"{args.dataset!r} already names table {dotted_table!r};"
            f" drop the extra {table!r}."
        )
    table = table or dotted_table
    known = catalog.table_names(declaration)
    if table and table not in known:
        raise catalog.CatalogError(core.no_such_table_message(name, table, known))
    return schema, table


def _qualified_name(
    dataset: str, rest: list[str], declaration: dict[str, Any]
) -> tuple[str | None, str | None]:
    tables = catalog.published_tables(declaration)
    known = [str(t["name"]) for t in tables if t.get("name")]
    schemas = {str(t["schema"]) for t in tables if t.get("schema")}
    if not rest:
        return None, None
    if len(rest) == 1:
        (part,) = rest
        if part in known:
            return None, part
        if part in schemas:
            return part, None
        raise catalog.CatalogError(core.no_such_table_message(dataset, part, known))
    if len(rest) == 2:
        schema, table = rest
        if schema not in schemas:
            raise catalog.CatalogError(
                f"Dataset {dataset!r} has no schema named {schema!r}."
                f" Run `queria schema {dataset}` to see its tables."
            )
        in_schema = [str(t["name"]) for t in tables if t.get("schema") == schema]
        if table not in in_schema:
            raise catalog.CatalogError(
                core.no_such_table_message(dataset, table, in_schema)
            )
        return schema, table
    raise catalog.CatalogError(
        "expected <dataset>, <dataset>.<table> or <dataset>.<schema>.<table>"
        f" (got {'.'.join([dataset, *rest])!r})"
    )


_SEARCH_LISTS = (
    ("col", "TEXT", "keep tables with a column matching TEXT; repeat to need several"),
    ("key", "ENTITY", "keep tables keyed by ENTITY (city, small_area, ...)"),
    ("value", "TEXT", "keep tables with a column holding a value that contains TEXT"),
    ("owner", "HANDLE", "keep datasets published by HANDLE"),
    ("dataset", "NAME", "keep these datasets (name or handle/name)"),
    ("license", "ID", "keep tables under this license"),
    ("tag", "TAG", "keep tables with this tag"),
)

_SEARCH_SINGLES = (
    "has", "no", "area", "year", "rows", "stars", "created", "archived"
)


def _range(text: str, cast: Any, low: str, high: str) -> dict[str, Any]:
    first, dots, last = text.partition("..")
    ends = ((low, first), (high, last)) if dots else ((low, first), (high, first))
    try:
        found = {key: cast(value) for key, value in ends if value}
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a range: {text}") from exc
    if not found:
        raise argparse.ArgumentTypeError(f"not a range: {text}")
    return found


def _int_range(text: str) -> dict[str, Any]:
    return _range(text, int, "min", "max")


def _date_range(text: str) -> dict[str, Any]:
    return _range(text, str, "from", "to")


def _search_conditions(args: argparse.Namespace) -> dict[str, Any]:
    built: dict[str, Any] = {
        name: getattr(args, name)
        for name in [*(spec[0] for spec in _SEARCH_LISTS), *_SEARCH_SINGLES]
        if getattr(args, name) is not None
    }
    text = " ".join(args.words).strip()
    if text:
        built["text"] = text
    if args.json is None:
        if not built:
            fail("queria search: give words, a condition (--col ...) or --json")
        return built
    if built:
        fail("queria search: --json replaces the words and the other conditions")
    raw = sys.stdin.read() if args.json == "-" else args.json
    try:
        conditions = json.loads(raw)
    except json.JSONDecodeError as exc:
        fail(f"queria search: --json is not JSON ({exc})")
    if not isinstance(conditions, dict):
        fail("queria search: --json must be a JSON object")
    return conditions


def _run_catalog(args: argparse.Namespace, token: str | None) -> None:
    client = catalog.Client(token)
    if args.command == "list":
        rows = catalog.dataset_rows(client.list_datasets())
        _emit_rows(catalog.DATASET_COLUMNS, rows, args.format, args.out)
        return
    if args.command == "search":
        result = client.search(
            _search_conditions(args), type=args.type, limit=args.limit
        )
        _emit_rows(
            catalog.SEARCH_COLUMNS,
            catalog.search_rows(result),
            args.format,
            args.out,
        )
        return
    if args.command == "schema" and not args.dataset:
        rows = catalog.every_table_rows(client)
        _emit_rows(catalog.EVERY_TABLE_COLUMNS, rows, args.format, args.out)
        return

    name, *rest = args.dataset.split(".")
    dataset, declaration = client.declaration(name)
    if args.command == "info":
        rows = catalog.info_rows(dataset, declaration)
        _emit_rows(catalog.INFO_COLUMNS, rows, args.format, args.out)
        return
    schema, table = _table_argument(args, name, rest, declaration)
    if args.command == "schema":
        rows = catalog.schema_rows(declaration, table, schema)
        _emit_rows(catalog.SCHEMA_COLUMNS, rows, args.format, args.out)
        return
    if not table:
        rows = catalog.column_rows(declaration, table, schema)
        _emit_rows(catalog.COLUMN_COLUMNS, rows, args.format, args.out)
        return
    handle, short = str(dataset["handle"]), str(dataset["name"])

    @functools.cache
    def profile_of(schema_name: str, table_name: str) -> dict[str, Any] | None:
        try:
            return client.profile(handle, short, schema_name, table_name)
        except catalog.CatalogError as exc:
            print(
                f"Could not read the ranges of {schema_name}.{table_name}: {exc}",
                file=sys.stderr,
            )
            return None

    rows = catalog.profiled_column_rows(declaration, profile_of, table, schema)
    _emit_rows(catalog.PROFILED_COLUMN_COLUMNS, rows, args.format, args.out)


def _run_platform(handler: Any, args: argparse.Namespace) -> None:
    try:
        handler(args)
    except api.ApiError as exc:
        fail(str(exc))


def _run_dataset_list(args: argparse.Namespace) -> None:
    owner = api.validate_handle(args.owner) if args.owner else None
    rows = [
        (d.slug, d.visibility, d.status)
        for d in reports._client(args).list_datasets(owner, shared=args.shared)
    ]
    _emit_rows(("dataset", "visibility", "status"), rows, args.format, args.out)


def _run_plan(args: argparse.Namespace) -> None:
    token, _ = auth.resolve_token(args.token)
    features = api.Client(token or "", anonymous=True).features()
    rows = [(name, "yes" if on else "no") for name, on in features.items()]
    _emit_rows(("feature", "available"), rows, args.format, args.out)
    print(f"Plans: {api.base_url()}/settings/plan", file=sys.stderr)


def _api_fields(args: argparse.Namespace) -> dict[str, str]:
    pairs = [f.partition("=") for f in args.field]
    if any(not sep for _, sep, _ in pairs):
        raise api.ApiError("-f takes KEY=VALUE")
    return {k: v for k, _, v in pairs}


def _api_input(args: argparse.Namespace) -> Any:
    if not args.input:
        return None
    try:
        return json.loads(_read_sql_file(args.input))
    except json.JSONDecodeError as exc:
        raise api.ApiError(f"--input is not JSON ({exc})") from exc


def _api_request(args: argparse.Namespace) -> tuple[str, str, Any]:
    fields = _api_fields(args)
    body = _api_input(args)
    method = (args.method or ("POST" if fields or body is not None else "GET")).upper()
    path = "/api/" + quote(
        args.path.lstrip("/").removeprefix("api/"), safe="/?&=%:@!$'()*+,;~"
    )
    if method == "GET":
        if body is not None:
            raise api.ApiError("a GET sends no body: use -f for query parameters")
        query = urlencode(fields)
        return method, f"{path}{'&' if '?' in path else '?'}{query}" if query else path, None
    if fields and body is not None and not isinstance(body, dict):
        raise api.ApiError("-f needs --input to be a JSON object")
    return method, path, {**(body or {}), **fields} if fields else body


def _run_api(args: argparse.Namespace) -> None:
    token, _ = auth.resolve_token(args.token)
    method, path, body = _api_request(args)
    try:
        result = api.Client(token or "", anonymous=True).request(method, path, body)
    except api.ApiError as exc:
        if exc.payload is not None:
            print(json.dumps(exc.payload, ensure_ascii=False, indent=2))
        raise
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main(argv: Sequence[str] | None = None) -> None:
    try:
        try:
            _main(argv)
        except SystemExit:
            sys.stdout.flush()
            raise
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)


def _main(argv: Sequence[str] | None) -> None:
    args = build_parser().parse_args(argv)

    global _command
    _command = args.command

    if args.command == "sql":
        args.query = _read_sql(args.query, args.file)

    if args.command == "telemetry":
        _run_telemetry(args)
        return

    if args.command == "docs":
        try:
            _run_docs(args)
        except docs.DocsError as exc:
            fail(str(exc))
        return

    if args.command == "skills":
        try:
            _run_skills(args)
        except skills.SkillsError as exc:
            fail(str(exc))
        return

    if args.command == "feedback":
        _run_feedback(args)
        return

    if args.command == "auth" and args.auth_command == "fdl-credential":
        from queria import fdl_credential

        if args.operation == "get":
            token, _ = auth.resolve_token(args.token)
            sys.stdout.write(fdl_credential.answer(sys.stdin.read(), token, args.storage))
        return

    telemetry.show_notice_once()
    telemetry.ask_sql_once()

    if args.command == "login":
        from queria import login

        login.run(no_browser=args.no_browser)
        _register_fdl_helper(args.storage)
        return

    if args.command == "logout":
        if auth.clear_token():
            print(f"Token removed from {auth.config_path()}")
        else:
            print(f"No token in {auth.config_path()}")
        print(
            "Tokens can also be revoked at https://queria.io/profile/api-keys"
        )
        return

    if args.command == "auth":
        _run_auth(args)
        return

    if args.command == "dataset":
        if args.dataset_command == "list":
            _run_platform(_run_dataset_list, args)
            return
        if args.dataset_command == "clone":
            raise SystemExit(dataset_clone.run(args))
        if args.dataset_command == "lint":
            raise SystemExit(lint.run(args))
        if args.dataset_command == "versions":
            from queria import dataset_versions

            raise SystemExit(dataset_versions.run(args))
        if args.dataset_command in ("share", "transfer"):
            from queria import sharing

            raise SystemExit(sharing.run(args))
        from queria import manage

        raise SystemExit(manage.run(args))

    if args.command == "fdl":
        raise SystemExit(fdl_v2.run(args))

    if args.command == "plan":
        _run_platform(_run_plan, args)
        return

    if args.command == "api":
        _run_platform(_run_api, args)
        return

    if args.command == "report":
        raise SystemExit(reports.run(args))

    if args.command == "dashboard":
        from queria import views

        raise SystemExit(views.run(args))

    token, _ = auth.resolve_token(args.token)

    if args.command in CATALOG_COMMANDS:
        ok = False
        try:
            _run_catalog(args, token)
            ok = True
        except (catalog.CatalogError, core.RateLimitError) as exc:
            fail(str(exc))
        finally:
            telemetry.track_command(
                args.command,
                frontend="cli",
                version=core.version(),
                success=ok,
                dataset=(getattr(args, "dataset", "") or "").split(".")[0],
            )
        return

    try:
        with status.waiting("Connecting to Queria"):
            conn = core.connect(
                args.storage, user_agent=core.user_agent_for("queria-cli"), token=token
            )
    except (RuntimeError, ValueError) as exc:
        fail(str(exc))

    ok = False
    rows: int | None = None
    started = time.monotonic()
    try:
        if args.command == "summarize":
            _emit(conn, core.summarize_sql(args.table), args.format, args.out)
        elif args.command == "sql":
            if not core.is_read_only(args.query):
                fail(core.READONLY_ERROR)
            count = core.statement_count(args.query)
            if count is not None and count > 1:
                fail(core.MULTI_STATEMENT_ERROR.format(count=count))
            if args.datasets:
                for spec in args.datasets.split(","):
                    if spec.strip():
                        conn.attach(*core.parse_dataset_spec(spec))
            rows = _emit_within(conn, args.query, args.format, args.out, args.timeout)
        ok = True
    except core.NoSuchDatasetError as exc:
        if exc.suggested:
            fail(str(exc))
        fail(core.no_such_dataset_message(exc.dataset, _catalog_names(token)))
    except (
        ValueError,
        catalog.CatalogError,
        core.RateLimitError,
        duckdb.ProgrammingError,
        duckdb.DataError,
    ) as exc:
        fail(str(exc))
    except duckdb.Error as exc:
        if _HTTP_TIMEOUT in str(exc):
            fail(SQL_TIMEOUT_ERROR)
        if isinstance(exc, duckdb.OperationalError):
            fail(str(exc))
        raise
    finally:
        conn.close()
        telemetry.track_command(
            args.command,
            frontend="cli",
            version=core.version(),
            success=ok,
            dataset=getattr(args, "dataset", "") or "",
        )
        if args.command == "sql" and args.storage == core.DEFAULT_STORAGE:
            telemetry.track_sql(
                args.query,
                version=core.version(),
                success=ok,
                error=None if ok else _failure_of(sys.exc_info()[1], args.out),
                rows=rows,
                duration_ms=round((time.monotonic() - started) * 1000),
                datasets=args.datasets or "",
            )


def _positive_seconds(text: str) -> float:
    try:
        seconds = float(text)
    except ValueError:
        seconds = 0.0
    if not seconds > 0:
        raise argparse.ArgumentTypeError(f"expected a number of seconds above 0, got {text!r}")
    return seconds


def _emit_within(
    conn: core.Connection,
    sql: str,
    fmt: str | None,
    out: str | None,
    timeout: float | None,
) -> int | None:
    """``_emit``, stopped with a message once ``timeout`` seconds have passed."""
    if timeout is None:
        return _emit(conn, sql, fmt, out)
    timed_out = threading.Event()
    done = threading.Event()

    def stop() -> None:
        if done.wait(min(timeout, threading.TIMEOUT_MAX)):
            return
        timed_out.set()
        # An interrupt stops only a query that is running, and attaching a dataset
        # takes several steps, so repeat it until the command ends.
        while not done.is_set():
            conn.interrupt()
            done.wait(0.1)

    watcher = threading.Thread(target=stop, daemon=True)
    watcher.start()
    try:
        return _emit(conn, sql, fmt, out)
    except duckdb.Error:
        # An interrupted ATTACH can come out as another error, such as a missing schema.
        if not timed_out.is_set():
            raise
        fail(
            f"The query stopped: it ran past --timeout {timeout:g}s. Read less of "
            "the table (a WHERE on its keys, fewer columns, or a smaller table), "
            "or give a longer --timeout."
        )
    finally:
        done.set()
        watcher.join()


_HTTP_TIMEOUT = "Timeout was reached"

SQL_TIMEOUT_ERROR = (
    "The query stopped: reading the data from data.queria.io timed out. "
    "It is not worth running again as is; read less of the table "
    "(a WHERE on its keys, fewer columns, or a smaller table) and try again."
)


def _failure_of(exc: BaseException | None, out: str | None) -> str | None:
    if not isinstance(exc, SystemExit):
        return None if exc is None else type(exc).__name__
    if _failure and out:
        return _failure.replace(os.path.abspath(out), "<out>").replace(out, "<out>")
    return _failure


if __name__ == "__main__":
    main()
