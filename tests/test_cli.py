from __future__ import annotations

import datetime as dt
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import duckdb
import pytest

from queria import catalog, cli


def run_cli(*argv: str) -> None:
    cli.main(list(argv))


def test_list_json(queria_api, capsys: pytest.CaptureFixture) -> None:
    run_cli("list", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    assert [r["datasource"] for r in records] == ["demo"]


def test_list_names_the_account_that_published_each_dataset(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    run_cli("list", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    assert [(r["handle"], r["datasource"]) for r in records] == [("alice", "demo")]


def test_list_reads_past_the_first_page(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    queria_api.catalog = [
        dict(queria_api.catalog[0], name=f"ds_{n:03d}")
        for n in range(catalog.PAGE_SIZE + 5)
    ]
    run_cli("list", "--format", "jsonl")
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == catalog.PAGE_SIZE + 5
    assert [get["query"]["offset"] for get in queria_api.gets] == [["0"], ["200"]]


def test_schema_without_a_dataset_lists_every_dataset_table(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    queria_api.catalog = [
        *queria_api.catalog,
        dict(queria_api.catalog[0], name="draft"),
    ]
    run_cli("schema", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    assert records == [
        {
            "handle": "alice",
            "datasource": "demo",
            "schema_name": "main",
            "table_name": "numbers",
            "description": "A tiny numbers table",
        }
    ]


def test_schema_of_a_qualified_name_skips_the_resolve(queria_api) -> None:
    run_cli("schema", "alice/demo")
    assert [get["path"] for get in queria_api.gets] == [
        "/api/catalog/datasets/alice/demo"
    ]


def test_schema_of_a_bare_name_is_resolved_first(queria_api) -> None:
    run_cli("schema", "demo")
    assert [get["path"] for get in queria_api.gets] == [
        "/api/catalog/resolve",
        "/api/catalog/datasets/alice/demo",
    ]


def test_a_name_that_only_looks_qualified_is_still_resolved(queria_api) -> None:
    with pytest.raises(SystemExit):
        run_cli("schema", "alice/../../../api/datasets")
    paths = [get["path"] for get in queria_api.gets]
    assert paths[0] == "/api/catalog/resolve"
    assert not any(".." in path for path in paths)


def test_search(queria_api, capsys: pytest.CaptureFixture) -> None:
    queria_api.search_result = {
        "datasets": [
            {
                "handle": "queria",
                "name": "zipcode",
                "description": "Japanese postal codes",
            }
        ],
        "entries": [
            {
                "entry_type": "column",
                "qualified_name": "queria/zipcode",
                "schema_name": "main",
                "table_name": "zipcodes",
                "column_name": "code",
                "description": "Postal code",
            }
        ],
    }
    run_cli("search", "postal", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    assert [(r["entry_type"], r["handle"], r["datasource"]) for r in records] == [
        ("dataset", "queria", "zipcode"),
        ("column", "queria", "zipcode"),
    ]
    assert records[1]["table_name"] == "zipcodes"


def test_search_passes_type_and_limit_to_the_api(queria_api) -> None:
    run_cli("search", "numbers", "--type", "columns", "--limit", "1")
    assert queria_api.calls[-1] == (
        "/api/catalog/search",
        {"conditions": {"text": "numbers"}, "limit": 1, "type": "columns"},
    )


def test_search_builds_the_json_from_the_options(queria_api) -> None:
    run_cli(
        "search", "人口", "--limit", "5", "--col", "町丁目", "--col", "人口",
        "--key", "small_area", "--has", "location", "--value", "コンビニ",
        "--rows", "1000..", "--year", "2020",
    )
    path, body = queria_api.calls[-1]
    assert body["conditions"] == {
        "col": ["町丁目", "人口"],
        "key": ["small_area"],
        "value": ["コンビニ"],
        "has": ["location"],
        "year": 2020,
        "rows": {"min": 1000},
        "text": "人口",
    }


def test_search_sends_json_as_is(queria_api) -> None:
    run_cli("search", "--json", '{"value": ["コンビニ"], "archived": true}')
    assert queria_api.calls[-1][1]["conditions"] == {"value": ["コンビニ"], "archived": True}


def test_search_json_replaces_the_other_conditions(queria_api) -> None:
    with pytest.raises(SystemExit, match="replaces"):
        run_cli("search", "人口", "--json", "{}")
    assert queria_api.calls == []


def test_search_without_a_condition_stops(queria_api) -> None:
    with pytest.raises(SystemExit, match="--json"):
        run_cli("search", " ")
    assert queria_api.calls == []


def test_info(queria_api, capsys: pytest.CaptureFixture) -> None:
    run_cli("info", "demo", "--format", "json")
    fields = {r["field"]: r["value"] for r in json.loads(capsys.readouterr().out)}
    assert fields["datasource"] == "demo"
    assert fields["handle"] == "alice"
    assert fields["license"] == "CC-BY-4.0"
    assert fields["license_url"] == "https://example.com/license"
    assert fields["source_url"] == "https://example.com/source"
    assert fields["homepage"] == "https://example.com/demo"
    assert fields["repository"] == "https://github.com/example/demo"
    assert fields["update_frequency"] == "daily"
    assert fields["topics_json"] == '["test"]'
    assert "readme" not in fields


def test_schema_lists_only_published_tables(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    run_cli("schema", "demo")
    out = capsys.readouterr().out
    assert "numbers" in out
    assert "stg_numbers" not in out


def test_columns_filtered(queria_api, capsys: pytest.CaptureFixture) -> None:
    run_cli("columns", "demo", "numbers", "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {r["column_name"] for r in records} == {"n", "label"}
    assert {r["data_type"] for r in records} == {"INTEGER", "VARCHAR"}


def test_columns_of_one_table_show_each_columns_range(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    queria_api.profiles["/api/catalog/datasets/alice/demo/profiles/main/numbers"] = {
        "rows": 3,
        "columns": [
            {"name": "n", "type": "integer", "null_count": 0, "distinct_count": 3,
             "min": 1, "max": 3},
            {"name": "label", "type": "varchar", "null_count": 1, "distinct_count": 2,
             "values": [{"value": "a", "count": 1}, {"value": "b", "count": 1}]},
        ],
    }
    run_cli("columns", "demo", "numbers", "--format", "jsonl")
    records = {
        r["column_name"]: r
        for r in map(json.loads, capsys.readouterr().out.strip().splitlines())
    }
    assert records["n"]["table_rows"] == 3
    assert (records["n"]["min"], records["n"]["max"]) == (1, 3)
    assert records["label"]["values"] == "a, b"
    assert records["label"]["null_count"] == 1


def test_columns_of_a_table_without_a_profile_leave_the_ranges_empty(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    run_cli("columns", "demo", "numbers", "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {r["column_name"] for r in records} == {"n", "label"}
    assert all(r["values"] is None and r["min"] is None for r in records)


def test_columns_of_one_table_say_when_the_ranges_could_not_be_read(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    queria_api.profiles["/api/catalog/datasets/alice/demo/profiles/main/numbers"] = 429
    run_cli("columns", "demo", "numbers", "--format", "jsonl")
    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.strip().splitlines()]
    assert {r["column_name"] for r in records} == {"n", "label"}
    assert all(r["min"] is None for r in records)
    assert "Could not read the ranges of main.numbers" in captured.err


def test_columns_of_a_view_list_the_columns_its_profile_measured(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    declaration = queria_api.declarations["demo"]
    declaration["tables"].append(
        {
            "schema": "main",
            "name": "numbers_view",
            "hidden": False,
            "materialized": "view",
            "columns": [{"name": "n", "type": "INTEGER", "description": "The number"}],
        }
    )
    queria_api.profiles["/api/catalog/datasets/alice/demo/profiles/main/numbers_view"] = {
        "rows": 2,
        "columns": [
            {"name": "n", "type": "INTEGER", "min": 1, "max": 2},
            {"name": "doubled", "type": "INTEGER", "min": 2, "max": 4},
        ],
    }
    run_cli("columns", "demo", "numbers_view", "--format", "jsonl")
    records = {
        r["column_name"]: r
        for r in map(json.loads, capsys.readouterr().out.strip().splitlines())
    }
    assert set(records) == {"n", "doubled"}
    assert records["n"]["description"] == "The number"
    assert (records["doubled"]["min"], records["doubled"]["max"]) == (2, 4)


def test_columns_without_a_table_lists_every_published_column(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    run_cli("columns", "demo", "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {(r["schema_name"], r["table_name"]) for r in records} == {("main", "numbers")}


def test_columns_tell_tables_of_the_same_name_apart_by_schema(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    queria_api.declarations["demo"]["tables"].append(
        {
            "schema": "other",
            "name": "numbers",
            "hidden": False,
            "columns": [{"name": "n", "type": "BIGINT"}],
        }
    )
    run_cli("columns", "demo", "numbers", "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [(r["schema_name"], r["column_name"]) for r in records] == [
        ("main", "n"),
        ("main", "label"),
        ("other", "n"),
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ("columns", "demo.main.numbers"),
        ("columns", "demo.numbers"),
        ("columns", "demo", "main", "numbers"),
    ],
)
def test_columns_takes_the_dotted_name_sql_uses(
    queria_api, capsys: pytest.CaptureFixture, argv: tuple[str, ...]
) -> None:
    run_cli(*argv, "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {r["column_name"] for r in records} == {"n", "label"}


def test_columns_with_a_schema_lists_the_dataset(
    queria_api, capsys: pytest.CaptureFixture
) -> None:
    run_cli("columns", "demo.main", "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {r["table_name"] for r in records} == {"numbers"}


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("demo.main.number", "no table named 'number'"),
        ("demo.number", "no table named 'number'"),
        ("demo.mian.numbers", "no schema named 'mian'"),
        ("demo.main.numbers.n", "expected <dataset>"),
    ],
)
def test_dotted_unknown_name_exits_non_zero(queria_api, name: str, message: str) -> None:
    with pytest.raises(SystemExit, match=message):
        run_cli("columns", name)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("demo", "mian", "numbers"), "no schema named 'mian'"),
        (("demo", "main", "number"), "no table named 'number'"),
        (("demo", "a", "b", "c"), "expected `queria columns"),
        (("demo.main", "main", "numbers"), "expected `queria columns"),
    ],
)
def test_columns_with_spaced_names_exits_non_zero(
    queria_api, argv: tuple[str, ...], message: str
) -> None:
    with pytest.raises(SystemExit, match=message):
        run_cli("columns", *argv)


def test_dotted_table_and_a_different_table_argument_conflict(queria_api) -> None:
    with pytest.raises(SystemExit, match="already names table 'numbers'"):
        run_cli("columns", "demo.main.numbers", "other")


@pytest.mark.parametrize(("command", "expected"), [("info", "alice"), ("schema", "numbers")])
def test_info_and_schema_take_a_dotted_name(
    queria_api, capsys: pytest.CaptureFixture, command: str, expected: str
) -> None:
    run_cli(command, "demo.main.numbers")
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ("info", "no_such_ds_xyz"),
        ("schema", "no_such_ds_xyz"),
        ("columns", "no_such_ds_xyz"),
    ],
)
def test_unknown_dataset_exits_non_zero(queria_api, argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit, match="No dataset named 'no_such_ds_xyz'") as exc:
        run_cli(*argv)
    assert exc.value.code != 0


def test_unknown_table_exits_non_zero(queria_api) -> None:
    with pytest.raises(SystemExit, match="no table named 'no_such_table_xyz'") as exc:
        run_cli("columns", "demo", "no_such_table_xyz")
    assert exc.value.code != 0


def test_unknown_dataset_suggests_a_close_name(queria_api) -> None:
    with pytest.raises(SystemExit, match="Did you mean: demo\\?"):
        run_cli("schema", "demoo")


def test_unknown_table_suggests_a_close_name(queria_api) -> None:
    with pytest.raises(SystemExit, match="Did you mean: numbers\\?"):
        run_cli("columns", "demo", "number")


def test_unknown_name_with_nothing_close_still_points_at_a_command(
    queria_api,
) -> None:
    with pytest.raises(SystemExit, match="queria list") as exc:
        run_cli("info", "no_such_ds_xyz")
    assert "Did you mean" not in str(exc.value)


def test_wrong_dataset_is_reported_before_the_table(queria_api) -> None:
    with pytest.raises(SystemExit, match="No dataset named"):
        run_cli("columns", "no_such_ds_xyz", "numbers")


def test_unknown_table_writes_no_out_file(queria_api, tmp_path: Path) -> None:
    out = tmp_path / "result.csv"
    with pytest.raises(SystemExit, match="no table named"):
        run_cli("columns", "demo", "no_such_table_xyz", "--out", str(out))
    assert not out.exists()


def test_list_markdown(queria_api, capsys: pytest.CaptureFixture) -> None:
    run_cli("list", "--format", "markdown")
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0] == "| handle | datasource | title | description |"
    assert lines[1] == "| --- | --- | --- | --- |"
    assert lines[2] == "| alice | demo | Demo dataset | Numbers for testing |"


def test_markdown_escapes_pipes_and_newlines(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT 'a|b' AS x, 'c\nd' AS y",
        "--format", "markdown",
    )
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[2] == "| a\\|b | c d |"


def _widths(lines: list[str]) -> set[int]:
    return {cli._width(line) for line in lines}


def test_table_folds_newlines_in_values(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    run_cli("--storage-url", storage, "sql", "SELECT 'a\nb' AS x, 'c' AS y")
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == ["x   | y", "----+--", "a b | c"]


def test_table_aligns_full_width_text(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT * FROM (VALUES ('人口', 1), ('ab', 2)) t(label, n)",
    )
    lines = capsys.readouterr().out.strip().splitlines()
    assert _widths(lines) == {len("label | n")}


def test_table_folds_to_the_terminal_width_without_losing_text(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    value = "あ" * 100
    run_cli(
        "--storage-url", storage,
        "sql", f"SELECT '{value}' AS description, 'short' AS x",
    )
    captured = capsys.readouterr()
    lines = [line for line in captured.out.splitlines() if line]
    assert _widths(lines) == {40}
    assert "…" not in captured.out
    assert "".join(line.split(" | ")[0].strip() for line in lines[2:]) == value
    assert "truncated" not in captured.err


def test_table_folds_english_at_a_space(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "30")
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT 'landfall within one hour of this time' AS description",
    )
    lines = capsys.readouterr().out.strip().splitlines()[2:]
    words = [line.strip() for line in lines]
    assert all(w == w.strip() for w in words)
    assert "landfall" in words[0]
    assert " ".join(words) == "landfall within one hour of this time"


def test_table_does_not_truncate_when_nobody_is_watching(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)
    long_value = "あ" * 100
    run_cli("--storage-url", storage, "sql", f"SELECT '{long_value}' AS description")
    captured = capsys.readouterr()
    assert long_value in captured.out
    assert "…" not in captured.out
    assert "truncated" not in captured.err


def test_table_says_nothing_about_truncation_when_it_fits(
    storage: str, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    run_cli("--storage-url", storage, "sql", "SELECT 'short' AS x")
    err = capsys.readouterr().err
    assert "(1 rows)" in err and "truncated" not in err


def test_sql_auto_attach_csv(storage: str, capsys: pytest.CaptureFixture) -> None:
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT n, label FROM demo.main.numbers ORDER BY n",
        "--format", "csv",
    )
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0] == "n,label"
    assert lines[1] == "1,one"


def test_sql_explains_an_empty_catalog_view(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli("--storage-url", storage, "sql", "SELECT table_name FROM information_schema.tables")
    err = capsys.readouterr().err
    assert "queria schema <dataset>" in err


def test_sql_out_json_explains_an_empty_catalog_view(
    storage: str, capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    out = tmp_path / "tables.json"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT table_name FROM information_schema.tables",
        "--out", str(out),
    )
    assert json.loads(out.read_text()) == []
    assert "queria schema <dataset>" in capsys.readouterr().err


def test_sql_out_csv_explains_an_empty_catalog_view(
    storage: str, capsys: pytest.CaptureFixture, tmp_path: Path
) -> None:
    out = tmp_path / "tables.csv"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT table_name FROM information_schema.tables",
        "--out", str(out),
    )
    assert "queria schema <dataset>" in capsys.readouterr().err


def test_sql_says_nothing_when_a_catalog_view_has_rows(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT database_name FROM duckdb_databases()",
    )
    assert "queria schema" not in capsys.readouterr().err


def test_sql_says_nothing_about_catalog_views_for_an_empty_table_query(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli("--storage-url", storage, "sql", "SELECT n FROM demo.main.numbers WHERE n > 100")
    assert "queria schema" not in capsys.readouterr().err


def test_summarize(storage: str, capsys: pytest.CaptureFixture) -> None:
    run_cli("--storage-url", storage, "summarize", "demo.numbers", "--format", "json")
    records = json.loads(capsys.readouterr().out)
    by_column = {r["column_name"]: r for r in records}
    assert by_column["n"]["count"] == 3


def test_sql_rejects_writes(storage: str) -> None:
    with pytest.raises(SystemExit, match="read-only"):
        run_cli("--storage-url", storage, "sql", "DROP TABLE demo.main.numbers")


def test_sql_syntax_error_is_a_message(storage: str) -> None:
    with pytest.raises(SystemExit, match="Parser Error"):
        run_cli("--storage-url", storage, "sql", "SELECT frm nonsense ((")


def test_sql_unknown_column_is_a_message(storage: str) -> None:
    with pytest.raises(SystemExit, match="Binder Error"):
        run_cli("--storage-url", storage, "sql", "SELECT nope FROM demo.main.numbers")


def test_sql_bad_cast_is_a_message(storage: str) -> None:
    with pytest.raises(SystemExit, match="Conversion Error"):
        run_cli("--storage-url", storage, "sql", "SELECT CAST('abc' AS INTEGER)")


def test_sql_unknown_dataset_is_a_message(storage: str, queria_api) -> None:
    with pytest.raises(SystemExit, match="No dataset named 'nosuchds'"):
        run_cli("--storage-url", storage, "sql", "SELECT * FROM nosuchds.ods.aed")


def test_sql_unknown_dataset_suggests_a_name(storage: str, queria_api) -> None:
    with pytest.raises(SystemExit, match="Did you mean: demo"):
        run_cli("--storage-url", storage, "sql", "SELECT * FROM demoo.main.numbers")


def test_sql_unknown_dataset_says_so_without_the_catalog(
    storage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUERIA_API_URL", "http://127.0.0.1:1")
    with pytest.raises(SystemExit, match="No dataset named 'nosuchds'"):
        run_cli("--storage-url", storage, "sql", "SELECT * FROM nosuchds.ods.aed")


def test_sql_read_failure_is_a_message(storage: str) -> None:
    with pytest.raises(SystemExit, match="No files found"):
        run_cli("--storage-url", storage, "sql", "SELECT * FROM 'none.csv'")


def test_sql_internal_duckdb_error_keeps_the_traceback(
    storage: str, monkeypatch: pytest.MonkeyPatch
) -> None:

    def boom(self: object, query: str) -> None:
        raise duckdb.InternalException("broken")

    monkeypatch.setattr("queria.core.Connection.sql", boom)
    with pytest.raises(duckdb.InternalException):
        run_cli("--storage-url", storage, "sql", "SELECT 1")


def test_sql_timeout_is_a_message(
    storage: str, monkeypatch: pytest.MonkeyPatch
) -> None:

    def timeout(self: object, query: str) -> None:
        raise duckdb.Error("Timeout was reached")

    monkeypatch.setattr("queria.core.Connection.sql", timeout)
    with pytest.raises(SystemExit, match="timed out") as exc_info:
        run_cli("--storage-url", storage, "sql", "SELECT 1")
    assert exc_info.value.code != 0


def test_sql_from_file(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    query = tmp_path / "query.sql"
    query.write_text(
        'SELECT n, label AS "$label" FROM demo.main.numbers ORDER BY n LIMIT 1\n',
        encoding="utf-8",
    )
    run_cli("--storage-url", storage, "sql", "-f", str(query), "--format", "json")
    assert json.loads(capsys.readouterr().out) == [{"n": 1, "$label": "one"}]


def test_sql_from_stdin(
    storage: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("SELECT 1 AS n"))
    run_cli("--storage-url", storage, "sql", "-", "--format", "json")
    assert json.loads(capsys.readouterr().out) == [{"n": 1}]


def test_sql_file_dash_reads_stdin(
    storage: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("SELECT 2 AS n"))
    run_cli("--storage-url", storage, "sql", "-f", "-", "--format", "json")
    assert json.loads(capsys.readouterr().out) == [{"n": 2}]


def test_sql_from_file_rejects_writes(storage: str, tmp_path: Path) -> None:
    query = tmp_path / "query.sql"
    query.write_text("DROP TABLE demo.main.numbers\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="read-only"):
        run_cli("--storage-url", storage, "sql", "-f", str(query))


def test_sql_missing_file(storage: str, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="Cannot read"):
        run_cli("--storage-url", storage, "sql", "-f", str(tmp_path / "nope.sql"))


def test_sql_empty_input(storage: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    with pytest.raises(SystemExit, match="empty"):
        run_cli("--storage-url", storage, "sql", "-")


def test_sql_without_a_query(storage: str) -> None:
    with pytest.raises(SystemExit, match="No query given"):
        run_cli("--storage-url", storage, "sql")


def test_sql_rejects_argument_and_file_together(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    with pytest.raises(SystemExit) as excinfo:
        run_cli(
            "--storage-url", storage,
            "sql", "SELECT 1", "-f", str(tmp_path / "query.sql"),
        )
    assert excinfo.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_sql_rejects_multiple_statements(storage: str) -> None:
    with pytest.raises(SystemExit, match="one statement"):
        run_cli(
            "--storage-url", storage, "sql", "SELECT 1 AS a; SELECT 2 AS b"
        )


def test_sql_from_file_rejects_multiple_statements(
    storage: str, tmp_path: Path
) -> None:
    query = tmp_path / "query.sql"
    query.write_text("SELECT 1 AS a;\nSELECT 2 AS b;\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="one statement"):
        run_cli("--storage-url", storage, "sql", "-f", str(query))


def test_sql_keeps_a_semicolon_inside_a_string_literal(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT 'a;b' AS x",
        "--format", "csv",
    )
    assert capsys.readouterr().out.strip().splitlines()[1] == "a;b"


def test_sql_from_file_allows_a_trailing_semicolon(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    query = tmp_path / "query.sql"
    query.write_text("SELECT 1 AS n;\n", encoding="utf-8")
    run_cli("--storage-url", storage, "sql", "-f", str(query), "--format", "json")
    assert json.loads(capsys.readouterr().out) == [{"n": 1}]


def test_sql_out_parquet(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "result.parquet"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT * FROM demo.main.numbers",
        "--out", str(out),
    )
    assert out.exists()
    count = duckdb.sql(f"SELECT count(*) FROM '{out}'").fetchall()[0][0]
    assert count == 3


def test_sql_out_csv(storage: str, tmp_path: Path) -> None:
    out = tmp_path / "result.csv"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT n, label FROM demo.main.numbers ORDER BY n",
        "--out", str(out),
    )
    assert out.read_text().splitlines()[:2] == ["n,label", "1,one"]


def test_sql_out_json(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    out = tmp_path / "result.json"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT n, label FROM demo.main.numbers ORDER BY n",
        "--out", str(out),
    )
    assert json.loads(out.read_text()) == [
        {"n": 1, "label": "one"},
        {"n": 2, "label": "two"},
        {"n": 3, "label": "three"},
    ]
    assert f"Wrote {out}" in capsys.readouterr().err


def test_sql_out_jsonl(storage: str, tmp_path: Path) -> None:
    out = tmp_path / "result.jsonl"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT n FROM demo.main.numbers ORDER BY n",
        "--out", str(out),
    )
    lines = out.read_text().strip().splitlines()
    assert [json.loads(line)["n"] for line in lines] == [1, 2, 3]


def test_out_json_matches_stdout_json(
    storage: str, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    query = "SELECT n, label, NULL AS empty FROM demo.main.numbers ORDER BY n"
    run_cli("--storage-url", storage, "sql", query, "--format", "json")
    printed = capsys.readouterr().out

    out = tmp_path / "result.json"
    run_cli("--storage-url", storage, "sql", query, "--out", str(out))
    assert out.read_text() == printed


@pytest.mark.parametrize(
    "query",
    [
        "SELECT '東京' AS name;",
        "SELECT '東京' AS name -- note",
        "SELECT '東京' AS name; -- note;",
    ],
)
def test_sql_out_csv_takes_a_terminator_and_comments(
    storage: str, tmp_path: Path, query: str
) -> None:
    out = tmp_path / "it's.csv"
    run_cli("--storage-url", storage, "sql", query, "--out", str(out))
    assert out.read_text(encoding="utf-8") == "name\n東京\n"


@pytest.mark.parametrize("name", ["result.csv", "result.json"])
def test_out_says_the_folder_is_missing(storage: str, tmp_path: Path, name: str) -> None:
    with pytest.raises(SystemExit, match="there is no folder"):
        run_cli("--storage-url", storage, "sql", "SELECT 1", "--out", str(tmp_path / "x" / name))


def test_out_rejects_unknown_extension(storage: str, tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match=r"\.csv, \.parquet, \.json, \.jsonl"):
        run_cli(
            "--storage-url", storage,
            "sql", "SELECT 1",
            "--out", str(tmp_path / "result.xlsx"),
        )


def test_out_rejects_conflicting_format(storage: str, tmp_path: Path) -> None:
    out = tmp_path / "result.csv"
    with pytest.raises(SystemExit, match="--format json contradicts --out"):
        run_cli(
            "--storage-url", storage,
            "sql", "SELECT 1",
            "--format", "json",
            "--out", str(out),
        )
    assert not out.exists()


def test_out_accepts_matching_format(storage: str, tmp_path: Path) -> None:
    out = tmp_path / "result.jsonl"
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT 1 AS a",
        "--format", "jsonl",
        "--out", str(out),
    )
    assert json.loads(out.read_text()) == {"a": 1}


def test_auth_set_status_clear_roundtrip(capsys: pytest.CaptureFixture) -> None:
    from queria import auth

    run_cli("auth", "status")
    assert "No token configured" in capsys.readouterr().out

    run_cli("auth", "set-token", "tok_abc12345")
    assert str(auth.config_path()) in capsys.readouterr().out
    assert (auth.config_path().stat().st_mode & 0o777) == 0o600

    run_cli("auth", "status")
    out = capsys.readouterr().out
    assert "tok_ab" in out and "tok_abc12345" not in out
    assert "config" in out

    run_cli("auth", "clear")
    capsys.readouterr()
    run_cli("auth", "status")
    assert "No token configured" in capsys.readouterr().out


def test_auth_status_prefers_flag_over_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "envtok123")
    run_cli("auth", "status")
    assert "(source: env)" in capsys.readouterr().out
    run_cli("--token", "flagtok123", "auth", "status")
    out = capsys.readouterr().out
    assert "flagto" in out and "(source: flag)" in out


def test_auth_status_reports_explicit_anonymous(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    run_cli("auth", "set-token", "tok_abc12345")
    capsys.readouterr()
    monkeypatch.setenv("QUERIA_TOKEN", "")
    run_cli("auth", "status")
    out = capsys.readouterr().out
    assert "Anonymous" in out and "No token configured" not in out
    assert "tok_ab" not in out


def test_auth_set_token_rejects_invalid(capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit, match="invalid token"):
        run_cli("auth", "set-token", "bad token'")


def test_token_flag_creates_http_secret(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli(
        "--storage-url", storage, "--token", "tok_abc123",
        "sql",
        "SELECT count(*) AS c FROM duckdb_secrets() WHERE name = 'queria_auth'",
        "--format", "json",
    )
    records = json.loads(capsys.readouterr().out)
    assert records[0]["c"] == 1


def test_version(capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit):
        run_cli("--version")
    assert capsys.readouterr().out.startswith("queria ")


def _local_endpoint(monkeypatch: pytest.MonkeyPatch, sent: list) -> None:
    from queria import feedback

    monkeypatch.setattr(feedback, "submit", lambda payload, **kw: sent.append(payload) or "fb-1")


def test_feedback_send_refuses_without_a_tty_and_without_yes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="not a terminal"):
        run_cli("feedback", "send", "estat に2025年のデータがない")
    assert sent == []


def test_feedback_send_with_yes_sends_and_still_shows_the_payload(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    run_cli(
        "feedback", "send", "estat に2025年のデータがない",
        "--kind", "dataset_request", "--dataset", "estat", "--yes",
    )
    captured = capsys.readouterr()
    assert len(sent) == 1
    assert sent[0]["kind"] == "dataset_request"
    assert sent[0]["dataset"] == "estat"
    assert sent[0]["submitted_via"] == "human"
    assert "estat に2025年のデータがない" in captured.err
    assert "Privacy policy" in captured.err
    assert "Sent." in captured.out


def test_feedback_send_declined_at_the_prompt_sends_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert sent == []
    assert "Not sent." in capsys.readouterr().err


def test_feedback_send_accepted_at_the_prompt(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "y")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert len(sent) == 1


def _answers(monkeypatch: pytest.MonkeyPatch, *replies: str) -> list:
    remaining = list(replies)
    asked: list = []

    def fake_input(*_args) -> str:
        asked.append(True)
        return remaining.pop(0)

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", fake_input)
    return asked


def test_feedback_send_treats_bare_enter_as_yes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    _answers(monkeypatch, "")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert len(sent) == 1


def test_feedback_send_ignores_stray_control_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    _answers(monkeypatch, "\x05y")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert len(sent) == 1


def test_feedback_send_reasks_on_an_unrecognized_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    asked = _answers(monkeypatch, "maybe", "y")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert len(asked) == 2, "the unrecognized answer must be re-asked"
    assert "Please answer y or n" in capsys.readouterr().err
    assert len(sent) == 1


def test_feedback_send_gives_up_after_repeated_unrecognized_answers(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    _answers(monkeypatch, "?", "??", "???")
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert sent == [], "never send without an answer we understood"
    assert "Not sent." in capsys.readouterr().err


def test_feedback_send_does_not_send_on_eof(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)

    def raise_eof(*_args) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", raise_eof)
    run_cli("feedback", "send", "docs のリンクが切れている")
    assert sent == []
    assert "Not sent." in capsys.readouterr().err


def test_feedback_send_refuses_a_message_holding_a_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list = []
    _local_endpoint(monkeypatch, sent)
    with pytest.raises(SystemExit, match="not sending"):
        run_cli("feedback", "send", "failed with qk_abcdefghij0123456789xyz", "--yes")
    assert sent == []


def test_feedback_status(capsys: pytest.CaptureFixture) -> None:
    run_cli("feedback", "status")
    assert "Client id:" in capsys.readouterr().out


def ok(*argv: str) -> None:
    with pytest.raises(SystemExit) as caught:
        run_cli(*argv)
    assert caught.value.code == 0


def test_create_owner_reaches_the_api(queria_api) -> None:
    ok("dataset", "create", "sales_2027", "--owner", "queria")
    _, body = queria_api.calls[-1]
    assert body["owner"] == "queria"


def test_create_without_owner_omits_the_key(queria_api) -> None:
    ok("dataset", "create", "sales_2027")
    _, body = queria_api.calls[-1]
    assert "owner" not in body


def test_edit_says_which_one_when_the_name_is_ambiguous(queria_api) -> None:
    queria_api.datasets = [
        {**queria_api.datasets[0], "handle": "alice", "full_name": "alice/sales"},
        {**queria_api.datasets[0], "handle": "queria", "full_name": "queria/sales"},
    ]
    with pytest.raises(SystemExit) as caught:
        run_cli("dataset", "edit", "sales", "--public")
    assert caught.value.code != 0


def test_edit_takes_the_qualified_name(queria_api) -> None:
    queria_api.datasets = [
        {**queria_api.datasets[0], "handle": "alice", "full_name": "alice/sales"},
        {**queria_api.datasets[0], "handle": "queria", "full_name": "queria/sales"},
    ]
    ok("dataset", "edit", "alice/sales", "--public")
    path, _ = queria_api.calls[-1]
    assert path == "/api/datasets/alice/sales"


def _run_with_closed_pipe(body: str) -> tuple[int, bytes]:
    script = f"from queria import cli\n{body}\ncli._main = body\ncli.main([])\n"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONUNBUFFERED"}
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin is not None
    assert proc.stdout is not None and proc.stderr is not None
    proc.stdout.read(1)
    proc.stdout.close()
    proc.stdin.close()
    stderr = proc.stderr.read()
    return proc.wait(timeout=30), stderr


def test_closed_pipe_exits_without_traceback() -> None:
    status, stderr = _run_with_closed_pipe(
        "def body(argv):\n"
        "    for _ in range(100_000):\n"
        "        print('x' * 80)\n"
    )
    assert status == 1
    assert stderr == b""


def test_closed_pipe_with_output_left_in_the_buffer() -> None:
    status, stderr = _run_with_closed_pipe(
        "import sys\n"
        "def body(argv):\n"
        "    print('x' * 20_000)\n"
        "    sys.stdout.flush()\n"
        "    print('tail')\n"
        "    sys.stdin.read()\n"
    )
    assert status == 1
    assert stderr == b""


def test_closed_pipe_with_output_left_when_the_command_exits() -> None:
    status, stderr = _run_with_closed_pipe(
        "import sys\n"
        "def body(argv):\n"
        "    print('x' * 20_000)\n"
        "    sys.stdout.flush()\n"
        "    print('tail')\n"
        "    sys.stdin.read()\n"
        "    raise SystemExit(0)\n"
    )
    assert status == 1
    assert stderr == b""


@pytest.mark.parametrize(
    "argv",
    [
        ("schema", "demo", "numbers"),
        ("schema", "demo", "main", "numbers"),
        ("schema", "demo.main.numbers"),
    ],
)
def test_schema_of_one_table_shows_its_description(
    queria_api, capsys: pytest.CaptureFixture, argv: tuple[str, ...]
) -> None:
    queria_api.declarations["demo"]["tables"].append(
        {"schema": "main", "name": "letters", "hidden": False, "columns": []}
    )
    run_cli(*argv, "--format", "jsonl")
    records = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [r["table_name"] for r in records] == ["numbers"]


def test_schema_of_an_unknown_table_exits_non_zero(queria_api) -> None:
    with pytest.raises(SystemExit, match="no table named 'number'"):
        run_cli("schema", "demo", "number")


def test_sql_stops_at_the_timeout(storage: str) -> None:
    with pytest.raises(SystemExit, match="ran past --timeout 0.2s"):
        run_cli(
            "--storage-url", storage,
            "sql", "SELECT count(*) FROM range(100000000000) WHERE hash(range) % 7 = 0",
            "--timeout", "0.2",
        )


def test_a_timeout_that_passes_before_the_query_starts_still_stops_it() -> None:
    class SlowToAttach:
        con = duckdb.connect()

        def sql(self, query: str) -> duckdb.DuckDBPyRelation:
            time.sleep(0.3)
            return self.con.sql(query)

        def interrupt(self) -> None:
            self.con.interrupt()

    # Ends after some seconds when nothing stops it.
    query = "SELECT count(*) FROM range(500000000) WHERE hash(range) % 7 = 0"
    with pytest.raises(SystemExit, match="ran past --timeout 0.1s"):
        cli._emit_within(SlowToAttach(), query, "csv", None, 0.1)


def test_sql_within_the_timeout_prints_the_result(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli("--storage-url", storage, "sql", "SELECT 1 AS n", "--timeout", "30", "--format", "csv")
    assert capsys.readouterr().out.splitlines() == ["n", "1"]


@pytest.mark.parametrize("seconds", ["0", "-1", "soon"])
def test_sql_refuses_a_timeout_that_is_not_positive(storage: str, seconds: str) -> None:
    with pytest.raises(SystemExit):
        run_cli("--storage-url", storage, "sql", "SELECT 1", "--timeout", seconds)


def test_columns_whose_names_differ_only_in_case_keep_their_values() -> None:
    rel = duckdb.connect().sql("SELECT TIMESTAMPTZ '2026-01-01 00:00:00+00' AS t, 1 AS \"T\"")
    assert cli._readable(rel).fetchall()[0][1] == 1


def test_sql_prints_geometries_as_wkt_and_zoned_times_as_text(
    storage: str, capsys: pytest.CaptureFixture
) -> None:
    run_cli(
        "--storage-url", storage,
        "sql", "SELECT ST_Point(1, 2) AS g, TIMESTAMPTZ '2026-01-01 00:00:00+00' AS t",
        "--format", "csv",
    )
    header, row = capsys.readouterr().out.splitlines()
    geometry, time_text = row.split(",")
    assert (header, geometry) == ("g,t", "POINT (1 2)")
    # The text is in the session's time zone, which follows the machine.
    shown = dt.datetime.fromisoformat(time_text + ":00")
    assert shown == dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


def test_a_list_of_geometries_is_printed_as_wkt() -> None:
    rel = duckdb.connect().sql("SELECT 'POINT(1 2)'::GEOMETRY AS g, ['POINT(1 2)'::GEOMETRY] AS list")
    assert cli._readable(rel).fetchall() == [("POINT (1 2)", "['POINT (1 2)']")]
