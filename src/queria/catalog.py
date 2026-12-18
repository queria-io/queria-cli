"""Reads the catalog from queria.io instead of the DuckLake catalog dataset."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from queria import api, auth, core

_TIMEOUT_S = 30

SEARCH_TYPES = ("datasets", "tables", "columns")

PAGE_SIZE = 200

_PARALLEL_READS = 16


class CatalogError(RuntimeError):
    """The catalog could not be read."""


class Client:
    """Reads ``/api/catalog/*``."""

    def __init__(
        self,
        token: str | None = None,
        *,
        url: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        self.token = token or None
        self.url = (url or api.base_url()).rstrip("/")
        self.user_agent = user_agent or core.user_agent_for("queria-cli")

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = urllib.parse.urlencode(
            {k: v for k, v in (params or {}).items() if v is not None}, doseq=True
        )
        return self._request(f"{path}{'?' + query if query else ''}", path)

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return self._request(path, path, json.dumps(body).encode())

    def _request(self, target: str, path: str, data: bytes | None = None) -> Any:
        try:
            extra = core.extra_headers()
        except ValueError as exc:
            raise CatalogError(str(exc)) from exc
        headers = {
            **extra,
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.url}{target}", data=data, headers=headers
        )
        try:
            with core.open_api(request, timeout=_TIMEOUT_S) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            raise _error(exc, path) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            unreachable = CatalogError(f"could not reach {self.url} ({exc})")
            unreachable.unreachable = True
            raise unreachable from exc
        try:
            return json.loads(payload) if payload else {}
        except json.JSONDecodeError as exc:
            raise CatalogError(f"{path}: the server did not return JSON") from exc

    def list_datasets(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        """Every dataset, following the pages."""
        rows: list[dict[str, Any]] = []
        while limit is None or len(rows) < limit:
            want = PAGE_SIZE if limit is None else min(PAGE_SIZE, limit - len(rows))
            payload = self._get(
                "/api/catalog/datasets", {"limit": want, "offset": len(rows)}
            )
            page = list(payload.get("datasets") or [])
            rows.extend(page)
            if not page or not payload.get("has_more"):
                break
        return rows

    def search(
        self,
        conditions: Mapping[str, Any],
        *,
        type: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Datasets and the tables/columns that matched, in one response."""
        body: dict[str, Any] = {"conditions": dict(conditions), "limit": limit}
        if type:
            body["type"] = type
        payload = self._post("/api/catalog/search", body)
        return {
            "datasets": list(payload.get("datasets") or []),
            "entries": list(payload.get("entries") or []),
            "has_more": bool(payload.get("has_more")),
        }

    def resolve(self, name: str) -> dict[str, Any]:
        """Short name to the row that owns it."""
        try:
            payload = self._get("/api/catalog/resolve", {"name": name})
        except CatalogError as exc:
            if getattr(exc, "not_found", False):
                missing = self._no_such_dataset(name)
                missing.not_found = True
                raise missing from exc
            raise
        dataset = payload.get("dataset")
        if not isinstance(dataset, dict):
            raise CatalogError(core.no_such_dataset_message(name, []))
        return dataset

    def declaration(self, name: str) -> tuple[dict[str, Any], dict[str, Any]]:
        """The row and the declaration it published, for one dataset."""
        handle, sep, short = name.partition("/")
        if not (
            sep and api.HANDLE_RE.fullmatch(handle) and api.NAME_RE.fullmatch(short)
        ):
            row = self.resolve(name)
            handle, short = str(row["handle"]), str(row["name"])
        try:
            payload = self._get(f"/api/catalog/datasets/{handle}/{short}")
        except CatalogError as exc:
            if getattr(exc, "not_found", False):
                raise self._no_such_dataset(name) from exc
            raise
        dataset = payload.get("dataset")
        declaration = payload.get("declaration")
        if not isinstance(dataset, dict) or not isinstance(declaration, dict):
            unpublished = CatalogError(
                f"{name} has not published a declaration yet, so there is "
                f"nothing to show. It is listed by `queria list`."
            )
            unpublished.unpublished = True  # type: ignore[attr-defined]
            raise unpublished
        return dataset, _tabledoc_names(declaration)

    def profile(
        self, handle: str, name: str, schema: str, table: str
    ) -> dict[str, Any] | None:
        """The table's profile: its row count and each column's range."""
        path = "/".join(
            urllib.parse.quote(part, safe="")
            for part in (handle, name, "profiles", schema, table)
        )
        try:
            payload = self._get(f"/api/catalog/datasets/{path}")
        except CatalogError as exc:
            if getattr(exc, "not_found", False):
                return None
            raise
        profile = payload.get("profile") if isinstance(payload, dict) else None
        return profile if isinstance(profile, dict) else None

    def _no_such_dataset(self, name: str) -> CatalogError:
        names = [str(row.get("name")) for row in self.list_datasets(limit=PAGE_SIZE)]
        return CatalogError(core.no_such_dataset_message(name, names))


def _error(exc: urllib.error.HTTPError, path: str) -> CatalogError:
    detail = ""
    try:
        payload = json.load(exc)
    except (json.JSONDecodeError, OSError, ValueError):
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            detail = str(error.get("message") or error.get("code") or "")
        elif isinstance(error, str):
            detail = error
    if exc.code == 404:
        error = CatalogError(detail or "not found")
        error.not_found = True  # type: ignore[attr-defined]
        return error
    if exc.code == 429:
        return CatalogError(core.RATE_LIMIT_MESSAGE)
    return CatalogError(f"GET {path} failed: {detail or f'HTTP {exc.code}'}")


def dataset_rows(datasets: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """``list``: one row per dataset."""
    return [
        (row.get("handle"), row.get("name"), row.get("title"), row.get("description"))
        for row in datasets
    ]


DATASET_COLUMNS = ("handle", "datasource", "title", "description")


def _period(start: Any, end: Any) -> str | None:
    first = start if isinstance(start, str) else ""
    last = end if isinstance(end, str) else ""
    if not first and not last:
        return None
    return first if first == last else f"{first}..{last}"


def search_rows(result: dict[str, Any]) -> list[tuple[Any, ...]]:
    """``search``: datasets first, then the tables and columns that matched."""
    rows: list[tuple[Any, ...]] = [
        (
            "dataset",
            row.get("handle"),
            row.get("name"),
            None,
            None,
            None,
            None,
            None,
            row.get("description"),
        )
        for row in result["datasets"]
    ]
    rows.extend(
        (
            entry.get("entry_type"),
            _handle(entry.get("qualified_name")),
            _short_name(entry.get("qualified_name")),
            entry.get("schema_name"),
            entry.get("table_name"),
            entry.get("column_name"),
            _period(entry.get("period_start"), entry.get("period_end")),
            entry.get("keys"),
            entry.get("description"),
        )
        for entry in result["entries"]
    )
    return rows


SEARCH_COLUMNS = (
    "entry_type",
    "handle",
    "datasource",
    "schema_name",
    "table_name",
    "column_name",
    "period",
    "keys",
    "description",
)


INFO_FIELDS = (
    "handle",
    "datasource",
    "title",
    "description",
    "license",
    "license_url",
    "source_url",
    "homepage",
    "repository",
    "update_frequency",
    "topics_json",
    "schemas_json",
    "updated_at",
)


def info_rows(
    dataset: dict[str, Any], declaration: dict[str, Any]
) -> list[tuple[str, str]]:
    """``info``: (field, value) pairs, skipping the ones with no value."""
    licenses = _records(declaration.get("licenses"))
    sources = _records(declaration.get("sources"))
    values = {
        "handle": dataset.get("handle"),
        "datasource": declaration.get("name") or dataset.get("name"),
        "title": declaration.get("title"),
        "description": declaration.get("description"),
        "license": ", ".join(str(item["id"]) for item in licenses if item.get("id")),
        "license_url": ", ".join(
            str(item["url"]) for item in licenses if item.get("url")
        ),
        "source_url": ", ".join(
            str(item["url"]) for item in sources if item.get("url")
        ),
        "homepage": declaration.get("homepage"),
        "repository": declaration.get("repository"),
        "update_frequency": declaration.get("update_frequency"),
        "topics_json": _json_or_none(declaration.get("topics")),
        "schemas_json": _json_or_none(declaration.get("schemas")),
        "updated_at": dataset.get("updated_at"),
    }
    return [
        (field, str(values[field]))
        for field in INFO_FIELDS
        if values.get(field) not in (None, "", [])
    ]


INFO_COLUMNS = ("field", "value")


def schema_rows(
    declaration: dict[str, Any],
    table: str | None = None,
    schema: str | None = None,
) -> list[tuple[Any, ...]]:
    """``schema``: the tables a reader can query, or one table (or one schema's)."""
    return [
        (entry.get("schema"), entry.get("name"), entry.get("description"))
        for entry in published_tables(declaration)
        if not table or entry.get("name") == table
        if not schema or entry.get("schema") == schema
    ]


SCHEMA_COLUMNS = ("schema_name", "table_name", "description")


def every_table_rows(client: Client) -> list[tuple[Any, ...]]:
    """``schema`` without a dataset: every dataset's tables, in one run."""

    def tables_of(row: dict[str, Any]) -> list[tuple[Any, ...]]:
        handle, name = str(row["handle"]), str(row["name"])
        try:
            _, declaration = client.declaration(f"{handle}/{name}")
        except CatalogError as exc:
            if getattr(exc, "unpublished", False):
                return []
            raise
        return [(handle, name, *table) for table in schema_rows(declaration)]

    with ThreadPoolExecutor(max_workers=_PARALLEL_READS) as pool:
        found = pool.map(tables_of, client.list_datasets())
        return [row for rows in found for row in rows]


EVERY_TABLE_COLUMNS = ("handle", "datasource", *SCHEMA_COLUMNS)


def column_rows(
    declaration: dict[str, Any],
    table: str | None = None,
    schema: str | None = None,
) -> list[tuple[Any, ...]]:
    """``columns``: every column, or one table's (or one schema's)."""
    return [
        (
            column.get("schema_name"),
            column.get("table_name"),
            column.get("name"),
            column.get("type"),
            column.get("description"),
        )
        for column in column_records(declaration, table, schema)
    ]


COLUMN_COLUMNS = (
    "schema_name",
    "table_name",
    "column_name",
    "data_type",
    "description",
)

PROFILED_COLUMN_COLUMNS = (
    *COLUMN_COLUMNS,
    "table_rows",
    "null_count",
    "distinct_count",
    "min",
    "max",
    "values",
)

LISTED_VALUES = 100


def profiled_column_rows(
    declaration: dict[str, Any],
    profile_of: Callable[[str, str], dict[str, Any] | None],
    table: str,
    schema: str | None = None,
) -> list[tuple[Any, ...]]:
    """``columns`` for one table, each column with its range."""
    rows: list[tuple[Any, ...]] = []
    for entry in published_tables(declaration):
        if entry.get("name") != table or (schema and entry.get("schema") != schema):
            continue
        entry_schema = entry.get("schema")
        profile = (
            profile_of(entry_schema, table) if isinstance(entry_schema, str) else None
        )
        rows.extend(
            (
                entry_schema,
                entry.get("name"),
                field.get("name"),
                field.get("type"),
                field.get("description"),
                *_range_cells(profile, field.get("name")),
            )
            for field in _profiled_fields(entry, profile)
        )
    return rows


def _profiled_fields(
    entry: dict[str, Any], profile: dict[str, Any] | None
) -> list[dict[str, Any]]:
    fields = _records(entry.get("columns"))
    if entry.get("materialized") != "view" or profile is None:
        return fields
    described = {field.get("name"): field for field in fields}
    return [
        {**described.get(column.get("name"), {}), "name": column.get("name"),
         "type": column.get("type")}
        for column in _records(profile.get("columns"))
    ]


def _range_cells(profile: dict[str, Any] | None, name: Any) -> tuple[Any, ...]:
    if profile is None:
        return (None,) * 6
    column = next(
        (c for c in _records(profile.get("columns")) if c.get("name") == name), {}
    )
    values = _records(column.get("values"))
    listed = (
        ", ".join(str(v.get("value")) for v in values)
        if values and len(values) <= LISTED_VALUES
        else None
    )
    return (
        profile.get("rows"),
        column.get("null_count"),
        column.get("distinct_count"),
        column.get("min"),
        column.get("max"),
        listed,
    )


def table_names(declaration: dict[str, Any]) -> list[str]:
    """The tables a name could have meant, for a "did you mean" message."""
    return [str(t["name"]) for t in published_tables(declaration) if t.get("name")]


def published_tables(declaration: dict[str, Any]) -> list[dict[str, Any]]:
    """Only the tables that are actually served."""
    return [
        table
        for table in _records(declaration.get("tables"))
        if table.get("hidden") is False
    ]


def column_records(
    declaration: dict[str, Any],
    table: str | None = None,
    schema: str | None = None,
) -> list[dict[str, Any]]:
    """Every published column, or one table's, as flat records."""
    return [
        {
            "schema_name": entry.get("schema"),
            "table_name": entry.get("name"),
            **field,
        }
        for entry in published_tables(declaration)
        if not table or entry.get("name") == table
        if not schema or entry.get("schema") == schema
        for field in _records(entry.get("columns"))
    ]


def _tabledoc_names(declaration: dict[str, Any]) -> dict[str, Any]:
    tables = _records(declaration.get("tables"))
    earlier = (
        "keywords" in declaration
        or any("fields" in table or "published" in table for table in tables)
        or any("path" in item for item in _records(declaration.get("sources")))
    )
    if not earlier:
        return declaration

    def link(item: dict[str, Any]) -> dict[str, Any]:
        rest = {k: v for k, v in item.items() if k != "path"}
        return {**rest, "url": item["path"]} if "path" in item else rest

    def column(field: dict[str, Any]) -> dict[str, Any]:
        rest = {k: v for k, v in field.items() if k != "semantic"}
        semantic = field.get("semantic")
        if (
            isinstance(semantic, dict)
            and semantic.get("role") == "entity"
            and isinstance(semantic.get("name"), str)
        ):
            return {**rest, "entity": semantic["name"]}
        if isinstance(semantic, dict) and semantic.get("role") == "dimension":
            return {**rest, "dimension": "categorical"}
        return rest

    def texts(record: dict[str, Any]) -> dict[str, Any]:
        rest = {k: v for k, v in record.items() if k != "keywords"}
        return {**rest, "topics": record["keywords"]} if "keywords" in record else rest

    def table(entry: dict[str, Any]) -> dict[str, Any]:
        rest = {
            k: v for k, v in texts(entry).items() if k not in ("fields", "published")
        }
        return {
            **rest,
            "hidden": entry.get("published") is not True,
            "sources": [link(item) for item in _records(entry.get("sources"))],
            "columns": [column(field) for field in _records(entry.get("fields"))],
        }

    return {
        **texts(declaration),
        "sources": [link(item) for item in _records(declaration.get("sources"))],
        "contributors": [
            link(item) for item in _records(declaration.get("contributors"))
        ],
        "tables": [table(entry) for entry in tables],
    }


def _records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value or [] if isinstance(item, dict)]


def _json_or_none(value: Any) -> str | None:
    return json.dumps(value, ensure_ascii=False) if value else None


def _short_name(qualified: Any) -> str | None:
    if not isinstance(qualified, str):
        return None
    return qualified.split("/", 1)[1] if "/" in qualified else qualified


def _handle(qualified: Any) -> str | None:
    if not isinstance(qualified, str) or "/" not in qualified:
        return None
    return qualified.split("/", 1)[0]


def list_datasets(
    *, limit: int | None = None, token: str | None = None
) -> list[dict[str, Any]]:
    """Every dataset you can read, as catalog rows."""
    return _client(token).list_datasets(limit=limit)


def search(
    conditions: str | Mapping[str, Any],
    *,
    type: str | None = None,
    limit: int = 50,
    token: str | None = None,
) -> dict[str, Any]:
    """Datasets, tables and columns matching ``conditions``."""
    body = {"text": conditions} if isinstance(conditions, str) else conditions
    return _client(token).search(body, type=type, limit=limit)


def info(name: str, *, token: str | None = None) -> dict[str, Any]:
    """One dataset's catalog row and the declaration it published."""
    dataset, declaration = _client(token).declaration(name)
    return {"dataset": dataset, "declaration": declaration}


def tables(name: str, *, token: str | None = None) -> list[dict[str, Any]]:
    """The tables of ``name`` that are actually published."""
    _, declaration = _client(token).declaration(name)
    return published_tables(declaration)


def columns(
    name: str, table: str | None = None, *, token: str | None = None
) -> list[dict[str, Any]]:
    """Every published column of ``name``, or one table's."""
    _, declaration = _client(token).declaration(name)
    if table is not None:
        known = table_names(declaration)
        if table not in known:
            raise CatalogError(core.no_such_table_message(name, table, known))
    return column_records(declaration, table)


def _client(token: str | None) -> Client:
    if token is None:
        token, _ = auth.resolve_token()
    return Client(token or None, user_agent=core.user_agent_for("queria-python"))
