
from __future__ import annotations

import pytest

import queria
from queria import catalog


def _row(name: str, handle: str = "alice") -> dict:
    return {
        "handle": handle,
        "name": name,
        "qualified_name": f"{handle}/{name}",
        "title": name.title(),
        "description": None,
        "keywords": [],
        "visibility": "public",
        "updated_at": "2026-07-31T00:00:00.000Z",
    }


def test_list_datasets_returns_the_catalog_rows(queria_api) -> None:
    rows = queria.list_datasets()
    assert [row["qualified_name"] for row in rows] == ["alice/demo"]
    assert rows[0]["title"] == "Demo dataset"
    assert rows[0]["keywords"] == ["test"]


def test_search_keeps_datasets_and_entries_apart(queria_api) -> None:
    queria_api.search_result = {
        "datasets": [_row("zipcode")],
        "entries": [
            {
                "entry_type": "column",
                "qualified_name": "alice/zipcode",
                "schema_name": "main",
                "table_name": "zipcodes",
                "column_name": "code",
                "description": "Postal code",
            }
        ],
        "has_more": True,
    }
    result = queria.search("postal")
    assert [row["name"] for row in result["datasets"]] == ["zipcode"]
    assert [entry["column_name"] for entry in result["entries"]] == ["code"]
    assert result["has_more"] is True


def test_search_posts_words_as_text(queria_api) -> None:
    queria.search("numbers", type="columns", limit=1)
    assert queria_api.calls[-1] == (
        "/api/catalog/search",
        {"conditions": {"text": "numbers"}, "limit": 1, "type": "columns"},
    )


def test_search_posts_the_conditions_as_given(queria_api) -> None:
    conditions = {"col": ["町丁目"], "value": ["コンビニ"], "rows": {"min": 1000}}
    queria.search(conditions)
    assert queria_api.calls[-1] == (
        "/api/catalog/search",
        {"conditions": conditions, "limit": 50},
    )


def test_info_returns_the_row_and_the_declaration(queria_api) -> None:
    result = queria.info("demo")
    assert result["dataset"]["qualified_name"] == "alice/demo"
    assert result["declaration"]["update_frequency"] == "daily"
    assert result["declaration"]["licenses"][0]["id"] == "CC-BY-4.0"


def test_tables_returns_the_declaration_entries(queria_api) -> None:
    tables = queria.tables("demo")
    assert [(t["schema"], t["name"]) for t in tables] == [("main", "numbers")]
    assert [f["name"] for f in tables[0]["columns"]] == ["n", "label"]


def test_columns_flattens_the_fields(queria_api) -> None:
    columns = queria.columns("demo")
    assert [(c["table_name"], c["name"], c["type"]) for c in columns] == [
        ("numbers", "n", "INTEGER"),
        ("numbers", "label", "VARCHAR"),
    ]
    assert {c["schema_name"] for c in columns} == {"main"}


def test_columns_can_be_narrowed_to_one_table(queria_api) -> None:
    assert queria.columns("demo", "numbers") == queria.columns("demo")


def test_unpublished_tables_are_left_out(queria_api) -> None:
    assert "stg_numbers" not in {t["name"] for t in queria.tables("demo")}
    assert "stg_numbers" not in {c["table_name"] for c in queria.columns("demo")}


def test_columns_of_an_unpublished_table_is_an_error(queria_api) -> None:
    with pytest.raises(queria.CatalogError, match="stg_numbers"):
        queria.columns("demo", "stg_numbers")


def test_columns_of_an_unknown_table_names_the_ones_that_exist(queria_api) -> None:
    with pytest.raises(queria.CatalogError, match="numbers"):
        queria.columns("demo", "numbres")


def test_an_unknown_dataset_is_an_error(queria_api) -> None:
    with pytest.raises(queria.CatalogError, match="no_such_ds_xyz"):
        queria.info("no_such_ds_xyz")


@pytest.mark.parametrize("name", ["alice\n/demo", "alice/demo\n", "alice/../../x"])
def test_a_name_that_cannot_be_a_url_is_still_a_catalog_error(
    queria_api, name: str
) -> None:
    with pytest.raises(queria.CatalogError):
        queria.info(name)


def test_list_datasets_returns_every_page(queria_api) -> None:
    queria_api.catalog = [_row(f"ds_{n:03d}") for n in range(catalog.PAGE_SIZE + 5)]
    assert len(queria.list_datasets()) == catalog.PAGE_SIZE + 5


def test_list_datasets_stops_at_the_limit(queria_api) -> None:
    queria_api.catalog = [_row(f"ds_{n:03d}") for n in range(10)]
    assert len(queria.list_datasets(limit=3)) == 3
    assert queria_api.gets[-1]["query"]["limit"] == ["3"]


def test_the_saved_token_is_sent_without_being_asked_for(queria_api) -> None:
    queria.list_datasets()
    assert queria_api.headers_seen[-1].get("Authorization") == "Bearer qk_testtoken123"


def test_an_empty_token_asks_for_the_anonymous_catalog(queria_api) -> None:
    queria.list_datasets(token="")
    assert "Authorization" not in queria_api.headers_seen[-1]


def test_an_explicit_token_wins(queria_api) -> None:
    queria.list_datasets(token="qk_other")
    assert queria_api.headers_seen[-1].get("Authorization") == "Bearer qk_other"


def test_search_rows_carry_each_tables_period_and_keys() -> None:
    rows = catalog.search_rows(
        {
            "datasets": [],
            "entries": [
                {
                    "entry_type": "table",
                    "qualified_name": "queria/e_stat",
                    "schema_name": "main",
                    "table_name": "census",
                    "column_name": None,
                    "period_start": "2015",
                    "period_end": "2020",
                    "keys": "city,small_area",
                    "description": "国勢調査",
                }
            ],
        }
    )
    assert dict(zip(catalog.SEARCH_COLUMNS, rows[0]))["period"] == "2015..2020"
    assert dict(zip(catalog.SEARCH_COLUMNS, rows[0]))["keys"] == "city,small_area"


@pytest.mark.parametrize(
    ("start", "end", "shown"),
    [
        ("2020", "2020", "2020"),
        ("2000-01-01", None, "2000-01-01.."),
        (None, "2020", "..2020"),
        (None, None, None),
        (2015, 2020, None),
    ],
)
def test_a_period_reads_the_way_the_remote_mcp_shows_it(start, end, shown) -> None:
    rows = catalog.search_rows(
        {
            "datasets": [],
            "entries": [{"entry_type": "table", "period_start": start, "period_end": end}],
        }
    )
    assert dict(zip(catalog.SEARCH_COLUMNS, rows[0]))["period"] == shown


def test_the_python_api_goes_by_queria_python(queria_api) -> None:
    from queria import core

    queria.search("population", token="")
    assert queria_api.headers_seen[-1].get("User-Agent") == (
        f"queria-python/{core.version()}"
    )


def test_a_declaration_under_the_earlier_names_is_read_under_tabledocs() -> None:
    from queria.catalog import _tabledoc_names

    earlier = {
        "keywords": ["test"],
        "sources": [{"title": "Example", "path": "https://example.com/source"}],
        "tables": [
            {
                "name": "numbers",
                "published": True,
                "fields": [
                    {"name": "code", "semantic": {"role": "entity", "name": "city"}},
                    {"name": "kind", "semantic": {"role": "dimension"}},
                ],
            },
            {"name": "stg", "fields": []},
        ],
    }
    assert _tabledoc_names(earlier) == {
        "topics": ["test"],
        "sources": [{"title": "Example", "url": "https://example.com/source"}],
        "contributors": [],
        "tables": [
            {
                "name": "numbers",
                "hidden": False,
                "sources": [],
                "columns": [
                    {"name": "code", "entity": "city"},
                    {"name": "kind", "dimension": "categorical"},
                ],
            },
            {"name": "stg", "hidden": True, "sources": [], "columns": []},
        ],
    }


def test_an_earlier_declaration_without_tables_is_renamed_too() -> None:
    from queria.catalog import _tabledoc_names

    earlier = {
        "keywords": ["test"],
        "sources": [{"path": "https://example.com/source"}],
        "tables": [],
    }
    renamed = _tabledoc_names(earlier)
    assert renamed["topics"] == ["test"]
    assert renamed["sources"] == [{"url": "https://example.com/source"}]
