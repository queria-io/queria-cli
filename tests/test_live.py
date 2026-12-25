
from __future__ import annotations

import pytest

import queria
from queria import catalog

pytestmark = pytest.mark.network


def test_production_auto_attach_query() -> None:
    with queria.connect() as conn:
        count = conn.sql(
            "SELECT count(*) FROM calendar.calendar.day "
            "WHERE date BETWEEN DATE '2026-01-01' AND DATE '2026-01-31'"
        ).fetchall()[0][0]
    assert count == 31


def test_production_spatial_query() -> None:
    with queria.connect() as conn:
        rows = conn.sql(
            "SELECT ST_X(geometry) FROM gsi.disaster.designated_shelters "
            "WHERE geometry IS NOT NULL LIMIT 3"
        ).fetchall()
    assert len(rows) == 3
    assert all(120 < r[0] < 150 for r in rows)


def test_production_catalog_commands_read_the_api() -> None:
    client = catalog.Client()
    names = [row["name"] for row in client.list_datasets()]
    assert "e_stat" in names
    assert "zipcode" in names

    dataset, declaration = client.declaration("gsi")
    assert dataset["handle"] == "queria"
    fields = dict(catalog.info_rows(dataset, declaration))
    assert fields["datasource"] == "gsi"
    assert fields["license_url"].startswith("https://")
    tables = catalog.schema_rows(declaration)
    assert tables and all(row[0] in {"disaster", "geography", "base_map"} for row in tables)
    columns = catalog.column_rows(declaration)
    assert any(row[2] == "GEOMETRY" for row in columns)


def test_production_search_narrows_with_a_second_word() -> None:
    client = catalog.Client()
    broad = client.search("人口")
    narrow = client.search("人口 つくば")
    total = lambda r: len(r["datasets"]) + len(r["entries"])  # noqa: E731
    assert total(narrow) < total(broad)
    assert total(narrow) > 0


def test_production_search_filters_by_type() -> None:
    client = catalog.Client()
    result = client.search("コード", entry_type="column", limit=10)
    assert result["datasets"] == []
    assert result["entries"]
    assert {entry["entry_type"] for entry in result["entries"]} == {"column"}
