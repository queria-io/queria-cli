from __future__ import annotations

import functools
import http.server
import json
import shutil
import threading
import urllib.parse
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import duckdb
import pytest

import queria
from queria import core


def _attached(conn: queria.Connection) -> set[str]:
    rows = conn.sql("SELECT database_name FROM duckdb_databases()").fetchall()
    return {r[0] for r in rows} - {"memory", "system", "temp"}


def _loaded_extensions(conn: queria.Connection) -> set[str]:
    rows = conn.sql(
        "SELECT extension_name FROM duckdb_extensions() WHERE loaded"
    ).fetchall()
    return {r[0] for r in rows}


def test_connect_attaches_nothing(storage: str) -> None:
    with queria.connect(storage) as conn:
        assert _attached(conn) == set()
        assert conn.sql("SELECT 1").fetchall()[0] == (1,)
        assert _attached(conn) == set()


def test_dataset_attaches_on_first_reference(storage: str) -> None:
    with queria.connect(storage) as conn:
        conn.sql("SELECT n FROM demo.main.numbers").fetchall()
        assert "demo" in _attached(conn)


def test_auto_attach_on_reference(storage: str) -> None:
    with queria.connect(storage) as conn:
        rows = conn.sql("SELECT n, label FROM demo.main.numbers ORDER BY n").fetchall()
    assert rows == [(1, "one"), (2, "two"), (3, "three")]


def test_attach_is_idempotent(storage: str) -> None:
    with queria.connect(storage) as conn:
        conn.attach("demo")
        conn.attach("demo")
        assert conn.sql("SELECT count(*) FROM demo.main.numbers").fetchall()[0][0] == 3


def test_auto_attach_on_two_part_reference(storage: str) -> None:
    with queria.connect(storage) as conn:
        rows = conn.sql("SELECT n FROM demo.numbers ORDER BY n").fetchall()
    assert rows == [(1,), (2,), (3,)]


def test_pivot_auto_attaches(storage: str) -> None:
    with queria.connect(storage) as conn:
        result = conn.sql("PIVOT demo.main.numbers ON label USING sum(n)")
        row = dict(zip(result.columns, result.fetchall()[0]))
    assert row == {"one": 1, "two": 2, "three": 3}


def test_missing_dataset_raises(storage: str) -> None:
    with queria.connect(storage) as conn:
        with pytest.raises(core.NoSuchDatasetError, match="No dataset named 'nope'"):
            conn.sql("SELECT * FROM nope.main.t")


def test_missing_dataset_over_http_asks_the_storage(gateway) -> None:
    with queria.connect(gateway.url) as conn:
        with pytest.raises(core.NoSuchDatasetError, match="nope"):
            conn.attach("nope")
    assert gateway.methods[-1] == "HEAD"
    assert gateway.requested[-1] == "/nope/metadata.db"


def test_the_token_does_not_follow_a_redirect_off_the_host() -> None:
    handler = core._KeepTokenOnHost()
    request = urllib.request.Request(
        "https://data.queria.io/demo/metadata.db",
        method="HEAD",
        headers={"Authorization": "Bearer qk_testtoken123"},
    )
    same_host = handler.redirect_request(
        request, None, 302, "Found", {}, "https://data.queria.io/elsewhere"
    )
    assert same_host.headers["Authorization"] == "Bearer qk_testtoken123"

    other_host = handler.redirect_request(
        request, None, 302, "Found", {}, "https://someone-else.example/x"
    )
    assert "Authorization" not in other_host.headers


def test_the_existence_check_asks_as_the_reader(gateway) -> None:
    with queria.connect(gateway.url, token="qk_testtoken123") as conn:
        with pytest.raises(core.NoSuchDatasetError):
            conn.attach("nope")
    assert gateway.headers_seen[-1]["Authorization"] == "Bearer qk_testtoken123"


def test_storage_that_is_down_keeps_its_error(gateway) -> None:
    gateway.miss_status = 503
    with queria.connect(gateway.url) as conn:
        with pytest.raises(duckdb.IOException):
            conn.attach("demo")


def test_a_dataset_the_storage_has_keeps_its_error(gateway) -> None:
    gateway.objects["/demo/metadata.db"] = b"not a duckdb file"
    with queria.connect(gateway.url) as conn:
        with pytest.raises(duckdb.IOException):
            conn.attach("demo")


def test_missing_schema_keeps_its_own_error(storage: str) -> None:
    with queria.connect(storage) as conn:
        conn.attach("demo")
        with pytest.raises(Exception, match='schema "typo" does not exist'):
            conn.sql("SELECT * FROM demo.typo.numbers")


def test_attach_rejects_bad_identifier(storage: str) -> None:
    with queria.connect(storage) as conn:
        with pytest.raises(ValueError):
            conn.attach("bad-name; DROP TABLE x")


def test_writes_rejected_by_engine(storage: str) -> None:
    with queria.connect(storage) as conn:
        with pytest.raises(Exception, match="(?i)read.only"):
            conn.sql("DELETE FROM demo.main.numbers")


def test_spatial_is_not_loaded_at_connect(storage: str) -> None:
    with queria.connect(storage) as conn:
        assert "spatial" not in _loaded_extensions(conn)


def test_distances_take_latitude_first(storage: str) -> None:
    with queria.connect(storage) as conn:
        meters = conn.sql(
            "SELECT ST_Distance_Sphere(ST_Point(35.0, 135.0), ST_Point(35.0, 136.0))"
        ).fetchall()[0][0]
    assert 90_000 < meters < 92_000


def test_spatial_loads_when_a_query_calls_it(storage: str) -> None:
    with queria.connect(storage) as conn:
        area = conn.sql(
            "SELECT ST_Area(ST_GeomFromText('POLYGON((0 0, 2 0, 2 2, 0 2, 0 0))'))"
        ).fetchall()[0][0]
        assert area == 4.0
        assert "spatial" in _loaded_extensions(conn)


def test_spatial_loads_for_a_table_function_too(storage: str) -> None:
    exc = duckdb.CatalogException(
        'Table Function with name "st_read" is not in the catalog, but it '
        "exists in the spatial extension."
    )
    with queria.connect(storage) as conn:
        assert conn._load_hinted_extension(exc) is True
        assert "spatial" in _loaded_extensions(conn)


def test_only_allow_listed_extensions_load_from_a_hint(storage: str) -> None:
    exc = duckdb.CatalogException(
        'Scalar Function with name "azure_x" is not in the catalog, but it '
        "exists in the azure extension."
    )
    with queria.connect(storage) as conn:
        assert conn._load_hinted_extension(exc) is False
        assert "azure" not in _loaded_extensions(conn)


def test_connect_with_token_creates_secret(storage: str) -> None:
    with queria.connect(storage, token="tok_abc-123") as conn:
        rows = conn.sql(
            "SELECT name, scope FROM duckdb_secrets() WHERE name = 'queria_auth'"
        ).fetchall()
    assert len(rows) == 1
    assert storage in rows[0][1]


def test_connect_without_token_creates_no_secret(storage: str) -> None:
    with queria.connect(storage) as conn:
        rows = conn.sql(
            "SELECT name FROM duckdb_secrets() WHERE name = 'queria_auth'"
        ).fetchall()
    assert rows == []


def test_connect_rejects_invalid_token(storage: str) -> None:
    with pytest.raises(ValueError, match="invalid token"):
        queria.connect(storage, token="tok', SCOPE ''); DROP SECRET x; --")


def test_rate_limit_detected_from_http_429() -> None:
    exc = duckdb.IOException(
        "HTTP GET error on 'https://data.queria.io/x' (HTTP 429)"
    )
    with pytest.raises(core.RateLimitError, match="queria auth set-token"):
        core._raise_if_rate_limited(exc)


def test_other_errors_are_not_rate_limits() -> None:
    core._raise_if_rate_limited(duckdb.IOException("HTTP 404"))
    core._raise_if_rate_limited(duckdb.BinderException("429"))


def test_summarize_sql_defaults_schema_to_main() -> None:
    assert core.summarize_sql("demo.numbers") == "SUMMARIZE demo.main.numbers"
    assert core.summarize_sql("demo.main.numbers") == "SUMMARIZE demo.main.numbers"


def test_summarize_sql_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        core.summarize_sql("numbers")
    with pytest.raises(ValueError):
        core.summarize_sql("a.b.c.d")
    with pytest.raises(ValueError):
        core.summarize_sql("demo.main.numbers; --")


def test_summarize_auto_attaches(storage: str) -> None:
    with queria.connect(storage) as conn:
        rows = conn.sql(core.summarize_sql("demo.numbers")).fetchall()
    assert {r[0] for r in rows} == {"n", "label"}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("zipcodes", ["zipcode"]),
        ("mart_datsets", ["mart_datasets", "mart_nodes"]),
        ("nodes", ["mart_nodes"]),
        ("mart", ["mart_datasets", "mart_nodes", "mart_columns"]),
        ("no_such_thing_xyz", []),
    ],
)
def test_suggestions(name: str, expected: list[str]) -> None:
    candidates = ["mart_datasets", "mart_nodes", "mart_columns", "zipcode"]
    assert core._suggestions(name, candidates) == expected


def test_suggestions_are_capped(storage: str) -> None:
    candidates = [f"mart_table_{i}" for i in range(10)]
    assert len(core._suggestions("mart_table", candidates)) == 3


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 1", True),
        ("  WITH t AS (SELECT 1) SELECT * FROM t", True),
        ("EXPLAIN SELECT 1", True),
        ("SUMMARIZE demo.main.numbers", True),
        ("PIVOT t ON a USING count(*)", True),
        ("UNPIVOT t ON a, b INTO NAME k VALUE v", True),
        ("-- most populous\nSELECT 1", True),
        ("/* why */ SELECT 1", True),
        ("-- one\n-- two\n  SELECT 1", True),
        ("DROP TABLE x", False),
        ("INSERT INTO t VALUES (1)", False),
        ("ATTACH 'x' AS y", False),
        ("UPDATE t SET x = 1", False),
        ("-- innocent\nATTACH 'x' AS y", False),
        ("/* unterminated SELECT 1", False),
    ],
)
def test_is_read_only(sql: str, expected: bool) -> None:
    assert core.is_read_only(sql) is expected


def test_is_read_only_only_looks_at_the_first_statement() -> None:
    assert core.is_read_only("SELECT 1; ATTACH 'x' AS y") is True


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 1", 1),
        ("SELECT 1;", 1),
        ("SELECT 1;;", 1),
        ("  SELECT 1 ;  ", 1),
        ("SELECT ';' AS s", 1),
        ("SELECT 1 -- ; comment", 1),
        ("WITH t AS (SELECT 1) SELECT * FROM t;", 1),
        ("SELECT 1; SELECT 2", 2),
        ("SELECT 1; ATTACH 'x' AS y", 2),
        ("PIVOT t ON a USING count(*)", 1),
        ("SELECT * FROM (PIVOT t ON a USING count(*))", 1),
        ("SELECT 1; PIVOT t ON a USING count(*)", 2),
        ("PIVOT t ON a USING count(*); ATTACH 'x' AS y", 2),
        ("not sql at all", None),
        ("", 0),
    ],
)
def test_statement_count(sql: str, expected: int | None) -> None:
    assert core.statement_count(sql) == expected


def test_user_agent_says_nothing_when_unaffiliated() -> None:
    assert core.user_agent_for("queria-cli") == f"queria-cli/{core.version()}"


def test_user_agent_carries_the_affiliation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUERIA_AFFILIATION", "internal")
    assert core.user_agent_for("queria-cli") == f"queria-cli/{core.version()} (aff=internal)"


def test_affiliation_falls_back_to_the_config_file() -> None:
    from queria import auth

    auth.config_path().parent.mkdir(parents=True, exist_ok=True)
    auth.config_path().write_text('affiliation = "internal"\n')
    assert core.affiliation() == "internal"


def test_env_wins_over_the_config_file(monkeypatch: pytest.MonkeyPatch) -> None:
    from queria import auth

    auth.config_path().parent.mkdir(parents=True, exist_ok=True)
    auth.config_path().write_text('affiliation = "stored"\n')
    monkeypatch.setenv("QUERIA_AFFILIATION", "fromenv")
    assert core.affiliation() == "fromenv"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "not a label",
        "こんにちは",
        "a" * 33,
        "1internal",
    ],
)
def test_affiliation_rejects_values_that_do_not_belong_in_a_header(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUERIA_AFFILIATION", value)
    assert core.affiliation() is None
    assert core.user_agent_for("queria-cli") == f"queria-cli/{core.version()}"


def test_affiliation_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUERIA_AFFILIATION", "  Internal  ")
    assert core.affiliation() == "internal"


def test_an_empty_affiliation_claims_nothing_and_ignores_the_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from queria import auth

    auth.config_path().parent.mkdir(parents=True, exist_ok=True)
    auth.config_path().write_text('affiliation = "internal"\n')
    monkeypatch.setenv("QUERIA_AFFILIATION", "")
    assert core.affiliation() is None


def test_a_rejected_affiliation_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("QUERIA_AFFILIATION", "internal_team")

    assert core.affiliation() is None
    err = capsys.readouterr().err
    assert "QUERIA_AFFILIATION" in err
    assert "internal_team" in err

    assert core.affiliation() is None
    assert capsys.readouterr().err == ""


class _ResolveStub(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.server.requested.append(self.path)
        self.server.headers_seen.append(dict(self.headers))
        if urllib.parse.urlparse(self.path).path == "/api/catalog/datasets":
            body = json.dumps(
                {"datasets": [{"name": n} for n in self.server.rows], "has_more": False}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        name = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get(
            "name", [""]
        )[0]
        status, message = self.server.status_for.get(name, (None, ""))
        row = self.server.rows.get(name)
        if status is not None:
            body = json.dumps({"error": {"code": "conflict", "message": message}}).encode()
        else:
            body = (
                json.dumps({"dataset": row}).encode()
                if row
                else json.dumps({"error": {"code": "not_found"}}).encode()
            )
        self.send_response(status or (200 if row else 404))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture
def resolver():
    server = HTTPServer(("127.0.0.1", 0), _ResolveStub)
    server.rows = {}
    server.status_for = {}
    server.requested = []
    server.headers_seen = []
    server.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_a_bare_name_attaches_where_the_server_says(storage: str, resolver) -> None:
    resolver.rows["demo"] = {
        "handle": "alice",
        "name": "demo",
        "qualified_name": "alice/demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("demo")
        assert conn.sql("SELECT count(*) FROM demo.main.numbers").fetchall()[0] == (3,)
    assert resolver.requested == ["/api/catalog/resolve?name=demo"]


def test_a_qualified_name_keeps_the_short_alias(storage: str, resolver) -> None:
    resolver.rows["alice/demo"] = {
        "handle": "alice",
        "name": "demo",
        "qualified_name": "alice/demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("alice/demo")
        assert conn.sql("SELECT count(*) FROM demo.main.numbers").fetchall()[0] == (3,)


def test_a_name_the_catalog_does_not_have_reads_as_a_typo(
    storage: str, resolver
) -> None:
    from queria import catalog as catalog_api

    with queria.connect(storage, api_url=resolver.url) as conn:
        with pytest.raises((core.NoSuchDatasetError, catalog_api.CatalogError),
                           match="nope"):
            conn.attach("nope")


def test_a_name_two_accounts_publish_keeps_the_catalog_message(
    storage: str, resolver
) -> None:
    from queria import catalog as catalog_api

    resolver.status_for["sales"] = (409, "sales is published by alice and bob")
    with queria.connect(storage, api_url=resolver.url) as conn:
        with pytest.raises(catalog_api.CatalogError, match="alice and bob"):
            conn.attach("sales")


def test_a_premium_dataset_without_the_plan_says_pro_is_needed(
    storage: str, resolver
) -> None:
    from queria import catalog as catalog_api

    resolver.rows["estimates"] = {
        "handle": "queria",
        "name": "estimates",
        "qualified_name": "queria/estimates",
        "visibility": "premium",
        "catalog_url": f"{storage}/demo/metadata.db",
        "pro_required": True,
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        with pytest.raises(catalog_api.CatalogError, match="Pro or organization plan"):
            conn.attach("estimates")


def test_a_dataset_that_does_not_allow_downloads_says_how_to_query_it(
    storage: str, resolver
) -> None:
    from queria import catalog as catalog_api

    resolver.rows["rates"] = {
        "handle": "queria",
        "name": "rates",
        "qualified_name": "queria/rates",
        "visibility": "public",
        "catalog_url": f"{storage}/demo/metadata.db",
        "download_restricted": True,
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        with pytest.raises(catalog_api.CatalogError, match="Queria MCP server"):
            conn.attach("rates")


def test_two_handles_cannot_share_one_alias(storage: str, resolver) -> None:
    for handle in ("alice", "bob"):
        resolver.rows[f"{handle}/demo"] = {
            "handle": handle,
            "name": "demo",
            "catalog_url": f"{storage}/demo/metadata.db"
            if handle == "alice"
            else f"{storage}/other/metadata.db",
        }
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("alice/demo")
        with pytest.raises(ValueError, match="already attached"):
            conn.attach("bob/demo")


def test_an_alias_reads_two_handles_of_the_same_name_together(
    storage: str, resolver
) -> None:
    root = Path(storage)
    if not (root / "twin").exists():
        shutil.copytree(root / "demo", root / "twin")
    for handle, path in (("alice", "demo"), ("bob", "twin")):
        resolver.rows[f"{handle}/demo"] = {
            "handle": handle,
            "name": "demo",
            "catalog_url": f"{storage}/{path}/metadata.db",
        }
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("alice/demo", alias="a")
        conn.attach("bob/demo", alias="b")
        assert conn.sql(
            "SELECT count(*) FROM a.main.numbers JOIN b.main.numbers USING (n)"
        ).fetchall()[0] == (3,)


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("alice/sales", ("alice/sales", None, None)),
        (" alice/sales as s ", ("alice/sales", "s", None)),
        ("alice/sales  AS\ts", ("alice/sales", "s", None)),
        ("sales", ("sales", None, None)),
        ("alice/sales@2025-final", ("alice/sales", None, "2025-final")),
        ("sales@releases/2025 as old", ("sales", "old", "releases/2025")),
        ("sales@", ("sales", None, "")),
    ],
)
def test_parse_dataset_spec(
    spec: str, expected: tuple[str, str | None, str | None]
) -> None:
    assert core.parse_dataset_spec(spec) == expected


def test_a_version_goes_on_the_catalog_url() -> None:
    url = "https://data.queria.io/datasets/alice/sales/metadata.db"
    assert core.catalog_url_at(url, "2025-final") == f"{url}?v=2025-final"
    assert core.catalog_url_at(f"{url}?x=1", "a/b") == f"{url}?x=1&v=a/b"


@pytest.mark.parametrize("version", ["", "Final", "../main", "a b", "x" * 129])
def test_a_version_that_is_no_ref_name_is_refused(version: str) -> None:
    with pytest.raises(ValueError, match="invalid version"):
        core.catalog_url_at("https://example.invalid/metadata.db", version)


def test_a_version_attaches_from_its_url_and_names_a_missing_one(
    resolver, gateway
) -> None:
    resolver.rows["alice/demo"] = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{gateway.url}/datasets/alice/demo/metadata.db",
    }
    with queria.connect(gateway.url, api_url=resolver.url) as conn:
        with pytest.raises(ValueError, match="no version or tag '2025-final'"):
            conn.attach("alice/demo", version="2025-final")
    assert "/datasets/alice/demo/metadata.db?v=2025-final" in gateway.requested


def test_an_empty_version_is_refused(storage: str) -> None:
    with queria.connect(storage) as conn:
        with pytest.raises(ValueError, match="invalid version"):
            conn.attach(*core.parse_dataset_spec("demo@"))


def test_a_missing_dataset_with_a_version_reads_as_missing(gateway) -> None:
    with queria.connect(gateway.url) as conn:
        with pytest.raises(core.NoSuchDatasetError):
            conn.attach("nosuch", version="2025-final")


def test_a_version_of_a_local_catalog_is_refused(storage: str) -> None:
    with queria.connect(storage) as conn:
        with pytest.raises(ValueError, match="earlier versions are read from"):
            conn.attach("demo", version="2025-final")


def test_two_versions_of_one_dataset_need_two_aliases(storage: str, resolver) -> None:
    resolver.rows["alice/demo"] = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("alice/demo")
        with pytest.raises(ValueError, match="alice/demo@2025-final as <alias>"):
            conn.attach("alice/demo", version="2025-final")


def test_the_same_dataset_spelled_both_ways_is_idempotent(
    storage: str, resolver
) -> None:
    row = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    resolver.rows["demo"] = row
    resolver.rows["alice/demo"] = row
    with queria.connect(storage, api_url=resolver.url) as conn:
        conn.attach("demo")
        conn.attach("alice/demo")
        conn.attach("demo")
        assert conn.sql("SELECT count(*) FROM demo.main.numbers").fetchall()[0] == (3,)


def test_a_storage_outage_is_not_a_missing_dataset(storage: str, resolver) -> None:
    resolver.rows["demo"] = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{storage}/gone/metadata.db",
    }
    with queria.connect(storage, api_url=resolver.url) as conn:
        with pytest.raises(duckdb.Error):
            conn.attach("demo")


def test_the_public_storage_resolves_names() -> None:
    with queria.connect(core.DEFAULT_STORAGE) as conn:
        assert conn._resolves_names() is True


def test_an_api_url_in_the_environment_opts_a_stand_in_in(
    storage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from queria import api

    monkeypatch.setenv(api.ENV_API_URL, "http://127.0.0.1:9")
    with queria.connect(storage) as conn:
        assert conn._resolves_names() is True


def test_the_token_reaches_the_resolver(storage: str, resolver) -> None:
    resolver.rows["demo"] = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    with queria.connect(storage, token="q" * 40, api_url=resolver.url) as conn:
        conn.attach("demo")
    assert resolver.headers_seen[-1].get("Authorization") == "Bearer " + "q" * 40


def test_the_resolver_hears_the_connections_user_agent(storage: str, resolver) -> None:
    resolver.rows["demo"] = {
        "handle": "alice",
        "name": "demo",
        "catalog_url": f"{storage}/demo/metadata.db",
    }
    with queria.connect(
        storage, user_agent="queria-python/9.9.9", api_url=resolver.url
    ) as conn:
        conn.attach("demo")
    assert resolver.headers_seen[-1].get("User-Agent") == "queria-python/9.9.9"


def test_a_local_storage_does_not_ask_anyone(storage: str) -> None:
    with queria.connect(storage) as conn:
        assert conn.sql("SELECT count(*) FROM demo.main.numbers").fetchall()[0] == (3,)


def test_data_files_are_read_from_the_datasets_data_folder() -> None:
    from queria.core import _data_path

    url = "https://data.queria.io/datasets/alice/sales/metadata.db"
    assert _data_path(f"{url}?v=1") == "https://data.queria.io/datasets/alice/sales/tables/"
    previous = "https://data.queria.io/datasets/alice/sales/ducklake.duckdb"
    assert _data_path(previous) == "https://data.queria.io/datasets/alice/sales/tables/"
    assert _data_path("/tmp/s/sales/metadata.db") == "/tmp/s/sales/tables/"


def _fdl_dataset(root: Path, version_id: str, dependencies: dict) -> None:
    (root / "versions" / version_id).mkdir(parents=True)
    (root / "refs" / "heads").mkdir(parents=True)
    (root / "HEAD").write_text("ref: refs/heads/main\n")
    (root / "refs" / "heads" / "main").write_text(f"{version_id}\n")
    (root / "versions" / version_id / "version.json").write_text(
        json.dumps({"fdl": "0.1", "id": version_id, "metadata": {"path": "metadata.db"}})
    )
    tables = {"tables": {}, "dependencies": dependencies}
    (root / "versions" / version_id / "tables.json").write_text(json.dumps(tables))


DEP_V1 = "019a0000-0000-7000-8000-000000000001"
DEP_V2 = "019a0000-0000-7000-8000-000000000002"
APP_V = "019a0000-0000-7000-8000-0000000000aa"


def test_a_view_reads_the_dependency_at_the_version_tables_json_pins(tmp_path: Path) -> None:
    dep = tmp_path / "census"
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")
    for version_id, rows in ((DEP_V1, 1), (DEP_V2, 2)):
        (dep / "versions" / version_id).mkdir(parents=True)
        con.execute(
            f"ATTACH 'ducklake:{dep}/versions/{version_id}/metadata.db' AS d "
            f"(DATA_PATH '{dep}/tables/')"
        )
        con.execute(f"CREATE TABLE d.main.numbers AS SELECT range AS n FROM range({rows})")
        con.execute("DETACH d")
        (dep / "versions" / version_id / "version.json").write_text(
            json.dumps({"fdl": "0.1", "id": version_id, "metadata": {"path": "metadata.db"}})
        )
    (dep / "refs" / "heads").mkdir(parents=True)
    (dep / "HEAD").write_text("ref: refs/heads/main\n")
    (dep / "refs" / "heads" / "main").write_text(f"{DEP_V2}\n")

    app = tmp_path / "app"
    app.mkdir()
    con.execute(
        f"ATTACH 'ducklake:{dep}/versions/{DEP_V1}/metadata.db' AS census "
        f"(READ_ONLY, DATA_PATH '{dep}/tables/', OVERRIDE_DATA_PATH true)"
    )
    con.execute(f"ATTACH 'ducklake:{app}/metadata.db' AS app (DATA_PATH '{app}/tables/')")
    con.execute("CREATE VIEW app.main.counted AS SELECT count(*) AS n FROM census.main.numbers")
    con.close()
    _fdl_dataset(app, APP_V, {"census": {"url": f"{dep}/", "version": DEP_V1}})

    with queria.connect(str(tmp_path)) as conn:
        assert conn.sql("SELECT n FROM app.main.counted").fetchall()[0] == (1,)


def test_a_dependency_without_a_version_reads_main(tmp_path: Path) -> None:
    dep = tmp_path / "census"
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")
    (dep / "versions" / DEP_V2).mkdir(parents=True)
    con.execute(
        f"ATTACH 'ducklake:{dep}/versions/{DEP_V2}/metadata.db' AS census "
        f"(DATA_PATH '{dep}/tables/')"
    )
    con.execute("CREATE TABLE census.main.numbers AS SELECT range AS n FROM range(2)")
    (dep / "versions" / DEP_V2 / "version.json").write_text(
        json.dumps({"fdl": "0.1", "id": DEP_V2})
    )
    (dep / "refs" / "heads").mkdir(parents=True)
    (dep / "HEAD").write_text("ref: refs/heads/main\n")
    (dep / "refs" / "heads" / "main").write_text(f"{DEP_V2}\n")
    app = tmp_path / "app"
    app.mkdir()
    con.execute(f"ATTACH 'ducklake:{app}/metadata.db' AS app (DATA_PATH '{app}/tables/')")
    con.execute("CREATE VIEW app.main.counted AS SELECT count(*) AS n FROM census.main.numbers")
    con.close()
    _fdl_dataset(app, APP_V, {"census": {"url": f"{dep}/"}})

    with queria.connect(str(tmp_path)) as conn:
        assert conn.sql("SELECT n FROM app.main.counted").fetchall()[0] == (2,)


def _census_at(dep: Path, version_id: str, rows: int) -> None:
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")
    (dep / "versions" / version_id).mkdir(parents=True)
    con.execute(
        f"ATTACH 'ducklake:{dep}/versions/{version_id}/metadata.db' AS census "
        f"(DATA_PATH '{dep}/tables/')"
    )
    con.execute(f"CREATE TABLE census.main.numbers AS SELECT range AS n FROM range({rows})")
    con.close()
    (dep / "versions" / version_id / "version.json").write_text(
        json.dumps({"fdl": "0.1", "id": version_id, "metadata": {"path": "metadata.db"}})
    )
    (dep / "refs" / "heads").mkdir(parents=True)
    (dep / "HEAD").write_text("ref: refs/heads/main\n")
    (dep / "refs" / "heads" / "main").write_text(f"{version_id}\n")


def _app_reading(app: Path, dep: Path, version_id: str, sql: str) -> None:
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")
    con.execute(
        f"ATTACH 'ducklake:{dep}/versions/{version_id}/metadata.db' AS census "
        f"(READ_ONLY, DATA_PATH '{dep}/tables/', OVERRIDE_DATA_PATH true)"
    )
    app.mkdir()
    con.execute(f"ATTACH 'ducklake:{app}/metadata.db' AS app (DATA_PATH '{app}/tables/')")
    con.execute(f"CREATE VIEW app.main.counted AS {sql}")
    con.close()
    _fdl_dataset(app, APP_V, {"census": {"url": f"{dep}/", "version": version_id}})


def test_a_view_naming_the_dependency_in_two_parts_reads_the_pinned_version(
    tmp_path: Path,
) -> None:
    dep = tmp_path / "census"
    _census_at(dep, DEP_V2, 2)
    _app_reading(tmp_path / "app", dep, DEP_V2, "SELECT count(*) AS n FROM census.numbers")

    with queria.connect(str(tmp_path)) as conn:
        assert conn.sql("SELECT n FROM app.main.counted").fetchall()[0] == (2,)
        assert conn._attached["census"] == f"{dep}/@{DEP_V2}"


def test_an_expired_dependency_is_refused(tmp_path: Path) -> None:
    dep = tmp_path / "census"
    _census_at(dep, DEP_V2, 2)
    _app_reading(tmp_path / "app", dep, DEP_V2, "SELECT count(*) AS n FROM census.main.numbers")
    (dep / "versions" / DEP_V2 / "expired.json").write_text("{}")

    with queria.connect(str(tmp_path)) as conn:
        with pytest.raises(ValueError, match="past retention or withdrawn"):
            conn.sql("SELECT n FROM app.main.counted")


def test_a_dependency_file_is_read_without_the_token_off_the_storage(gateway) -> None:
    gateway.objects["/HEAD"] = b"ref: refs/heads/main\n"
    with queria.connect(
        "https://storage.example.invalid", token="qk_testtoken123"
    ) as conn:
        assert conn._read_text(f"{gateway.url}/HEAD") == "ref: refs/heads/main\n"
    assert "Authorization" not in gateway.headers_seen[-1]


def _census_and_app(tmp_path: Path, apps: dict[str, str | None]) -> None:
    dep = tmp_path / "census"
    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")
    for version_id, rows in ((DEP_V1, 1), (DEP_V2, 2)):
        (dep / "versions" / version_id).mkdir(parents=True)
        con.execute(
            f"ATTACH 'ducklake:{dep}/versions/{version_id}/metadata.db' AS d "
            f"(DATA_PATH '{dep}/tables/')"
        )
        con.execute(f"CREATE TABLE d.main.numbers AS SELECT range AS n FROM range({rows})")
        con.execute("DETACH d")
        (dep / "versions" / version_id / "version.json").write_text(
            json.dumps({"fdl": "0.1", "id": version_id, "metadata": {"path": "metadata.db"}})
        )
    (dep / "refs" / "heads").mkdir(parents=True)
    (dep / "HEAD").write_text("ref: refs/heads/main\n")
    (dep / "refs" / "heads" / "main").write_text(f"{DEP_V2}\n")
    con.execute(
        f"ATTACH 'ducklake:{dep}/versions/{DEP_V1}/metadata.db' AS census "
        f"(READ_ONLY, DATA_PATH '{dep}/tables/', OVERRIDE_DATA_PATH true)"
    )
    for app_name, pinned in apps.items():
        app = tmp_path / app_name
        app.mkdir()
        con.execute(f"ATTACH 'ducklake:{app}/metadata.db' AS a (DATA_PATH '{app}/tables/')")
        con.execute("CREATE VIEW a.main.counted AS SELECT count(*) AS n FROM census.main.numbers")
        con.execute("DETACH a")
        entry = {"url": f"{dep}/"} if pinned is None else {"url": f"{dep}/", "version": pinned}
        _fdl_dataset(app, APP_V, {"census": entry})
    con.close()


def test_two_datasets_pinning_one_name_at_different_versions_are_refused(
    tmp_path: Path,
) -> None:
    _census_and_app(tmp_path, {"app1": DEP_V1, "app2": DEP_V2})
    with queria.connect(str(tmp_path)) as conn:
        assert conn.sql("SELECT n FROM app1.main.counted").fetchall()[0] == (1,)
        with pytest.raises(ValueError, match="read 'census' at"):
            conn.attach("app2")


def test_a_pin_without_a_version_matches_mains_id(tmp_path: Path) -> None:
    _census_and_app(tmp_path, {"app1": None, "app2": DEP_V2})
    with queria.connect(str(tmp_path)) as conn:
        assert conn.sql("SELECT n FROM app1.main.counted").fetchall()[0] == (2,)
        assert conn.sql("SELECT n FROM app2.main.counted").fetchall()[0] == (2,)


_OLD = "01a2a703-c2da-75ed-b76d-cd4e0c28daa3"
_NEW = "01a2aade-ae1b-752f-b8ac-6e316a45d507"
_GONE = "01a2a052-fb19-76f1-a16c-c4933924bed5"


def _release(version: str, commit: str, **marks: str) -> dict:
    return {"name": version, "fdl:version": version, "fdl:commit": commit, **marks}


def _iceberg_table(url: str, column: str) -> dict:
    return {
        "metadata-location": f"{url}/metadata/v1.metadata.json",
        "metadata": {
            "format-version": 2,
            "table-uuid": "934c8b90-bc48-5460-8c5e-a5a431f81880",
            "location": url,
            "last-sequence-number": 0,
            "last-updated-ms": 0,
            "last-column-id": 1,
            "schemas": [
                {
                    "schema-id": 0,
                    "type": "struct",
                    "fields": [{"id": 1, "name": column, "required": False, "type": "string"}],
                }
            ],
            "current-schema-id": 0,
            "partition-specs": [{"spec-id": 0, "fields": []}],
            "default-spec-id": 0,
            "last-partition-id": 999,
            "sort-orders": [{"order-id": 0, "fields": []}],
            "default-sort-order-id": 0,
            "snapshots": [],
        },
        "config": {},
    }


@pytest.fixture
def iceberg(gateway, resolver):
    """alice/sales as an Iceberg REST catalog: 9.0.0 is older than 10.0.0."""
    path = "/datasets/alice/sales"
    listed = {
        "resources": [
            _release("10.0.0", _NEW),
            _release("9.0.0", _OLD),
            _release("11.0.0", _GONE, **{"fdl:withdrawn": "2026-12-25T00:00:00Z"}),
            _release("12.0.0", _GONE, **{"fdl:expired": "2026-12-26T00:00:00Z"}),
        ]
    }
    gateway.objects[f"{path}/datapackage.json"] = json.dumps(listed).encode()
    for commit, column in ((_OLD, "before"), (_NEW, "after")):
        rest = f"{path}/rest/{commit}/v1"
        gateway.objects[f"{rest}/config?warehouse=sales"] = b'{"defaults":{},"overrides":{}}'
        gateway.objects[f"{rest}/config?warehouse=old"] = b'{"defaults":{},"overrides":{}}'
        gateway.objects[f"{rest}/namespaces"] = b'{"namespaces":[["main"]]}'
        gateway.objects[f"{rest}/namespaces/main"] = b'{"namespace":["main"],"properties":{}}'
        gateway.objects[f"{rest}/namespaces/main/tables"] = (
            b'{"identifiers":[{"namespace":["main"],"name":"orders"}]}'
        )
        gateway.objects[f"{rest}/namespaces/main/tables/orders"] = json.dumps(
            _iceberg_table(f"{gateway.url}{path}/catalog/{commit}/main.orders", column)
        ).encode()
    resolver.rows["alice/sales"] = {
        "handle": "alice",
        "name": "sales",
        "catalog_url": f"{gateway.url}{path}/rest",
    }
    return gateway


def test_an_iceberg_dataset_reads_its_latest_version(iceberg, resolver) -> None:
    with queria.connect(iceberg.url, api_url=resolver.url, token="qk_test") as conn:
        conn.attach("alice/sales")
        assert conn.sql("SELECT * FROM sales.main.orders").columns == ["after"]
        assert conn.sql("SELECT * FROM sales.orders").columns == ["after"]
    rest = [
        headers.get("Authorization")
        for path, headers in zip(iceberg.requested, iceberg.headers_seen, strict=True)
        if f"/rest/{_NEW}/" in path
    ]
    assert rest and set(rest) == {"Bearer qk_test"}


def test_an_iceberg_dataset_without_a_main_schema_attaches(iceberg, resolver) -> None:
    rest = f"/datasets/alice/sales/rest/{_NEW}/v1"
    iceberg.objects[f"{rest}/namespaces"] = b'{"namespaces":[["shop"]]}'
    iceberg.objects[f"{rest}/namespaces/shop"] = b'{"namespace":["shop"],"properties":{}}'
    iceberg.objects[f"{rest}/namespaces/shop/tables"] = (
        b'{"identifiers":[{"namespace":["shop"],"name":"orders"}]}'
    )
    iceberg.objects[f"{rest}/namespaces/shop/tables/orders"] = iceberg.objects.pop(
        f"{rest}/namespaces/main/tables/orders"
    )
    del iceberg.objects[f"{rest}/namespaces/main"]
    with queria.connect(iceberg.url, api_url=resolver.url) as conn:
        conn.attach("alice/sales")
        assert conn.sql("SELECT * FROM sales.shop.orders").columns == ["after"]


@pytest.mark.parametrize("version", ["9.0.0", _OLD])
def test_an_iceberg_dataset_reads_a_version_next_to_the_latest(
    iceberg, resolver, version: str
) -> None:
    with queria.connect(iceberg.url, api_url=resolver.url) as conn:
        conn.attach("alice/sales")
        conn.attach("alice/sales", alias="old", version=version)
        assert conn.sql("SELECT * FROM old.main.orders").columns == ["before"]
        with pytest.raises(ValueError, match="already attached"):
            conn.attach("alice/sales", version=version)


@pytest.mark.parametrize(
    ("version", "message"),
    [
        ("1.2.3", "no version or tag '1.2.3'"),
        ("11.0.0", "past retention or withdrawn"),
        ("12.0.0", "past retention or withdrawn"),
        ("", "invalid version"),
    ],
)
def test_an_iceberg_version_that_cannot_be_read_is_named(
    iceberg, resolver, version: str, message: str
) -> None:
    with queria.connect(iceberg.url, api_url=resolver.url) as conn:
        with pytest.raises(ValueError, match=message):
            conn.attach("alice/sales", version=version)


def _list_versions(gateway, *entries: dict) -> None:
    gateway.objects["/datasets/alice/sales/datapackage.json"] = json.dumps(
        {"resources": list(entries)}
    ).encode()


@pytest.mark.parametrize(
    "older",
    [_release("9.0.0", _OLD), {"name": "9.0.0", "fdl:commit": _OLD}],
    ids=["mixed", "named only"],
)
def test_a_version_numbered_by_its_name_is_read(iceberg, resolver, older: dict) -> None:
    _list_versions(iceberg, older, {"name": "10.0.0", "fdl:commit": _NEW})
    with queria.connect(iceberg.url, api_url=resolver.url) as conn:
        conn.attach("alice/sales")
        assert conn.sql("SELECT * FROM sales.main.orders").columns == ["after"]
        conn.attach("alice/sales", alias="old", version="9.0.0")
        assert conn.sql("SELECT * FROM old.main.orders").columns == ["before"]


def test_an_unreadable_version_does_not_make_an_earlier_one_the_latest(
    iceberg, resolver
) -> None:
    _list_versions(iceberg, _release("9.0.0", _OLD), {"fdl:commit": _NEW})
    with queria.connect(iceberg.url, api_url=resolver.url) as conn:
        with pytest.raises(ValueError, match="Upgrade queria"):
            conn.attach("alice/sales")
        conn.attach("alice/sales", version="9.0.0")
        assert conn.sql("SELECT * FROM sales.main.orders").columns == ["before"]


def test_sql_prints_what_the_catalog_answered(storage: str, resolver, monkeypatch) -> None:
    from queria import cli

    resolver.status_for["sales"] = (426, "Upgrade queria to read alice/sales.")
    monkeypatch.setenv("QUERIA_API_URL", resolver.url)
    monkeypatch.setattr(
        "sys.argv", ["queria", "--storage-url", storage, "sql", "SELECT * FROM sales.main.orders"]
    )
    with pytest.raises(SystemExit, match="Upgrade queria to read alice/sales"):
        cli.main()
