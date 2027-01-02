"""Core connection helpers for Queria's public catalogs (DuckLake and Iceberg)."""

from __future__ import annotations

import difflib
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any

import duckdb

from queria import auth

DEFAULT_STORAGE = "https://data.queria.io"
MAX_AUTO_ATTACH = 8
PRO_REQUIRED_MESSAGE = (
    "This is a premium dataset. Reading its contents requires a Pro or "
    "organization plan (https://queria.io/pricing). Its tables and columns "
    "are free to browse."
)

DOWNLOAD_RESTRICTED_MESSAGE = (
    "The publisher's terms do not allow this dataset to be downloaded. Query it "
    "through the Queria MCP server (https://docs.queria.io/mcp), which returns "
    "results only."
)

MIN_DUCKDB = (2, 0, 1)

_IDENT_RE = re.compile(r"^[A-Za-z0-9_]+$")
_AS_RE = re.compile(r"\s+as\s+", re.IGNORECASE)
_VERSION_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*(/[a-z0-9][a-z0-9._-]*)*$")
_VERSION_MAX = 128
_VERSION_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

_AFFILIATION_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

_rejected_affiliations: set[str] = set()

# A name in three parts with an unknown catalog: `schema "<catalog>.<schema>" does not exist`
_MISSING_CATALOG_RE = re.compile(r'schema "([A-Za-z0-9_]+)\.[^"]*" does not exist')
_MISSING_SCHEMA_RE = re.compile(r'schema "?([A-Za-z0-9_]+)"? does not exist')

_LAZY_EXTENSIONS = frozenset({"spatial"})
_HINTED_EXTENSION_RE = re.compile(r"but it exists in the ([a-z0-9_]+) extension")

_READONLY_RE = re.compile(
    r"^(with|select|describe|show|pragma|explain|summarize|values|table|from"
    r"|pivot|unpivot)\b",
    re.IGNORECASE,
)

_LEADING_NOISE_RE = re.compile(r"\A(?:\s+|--[^\n]*|/\*.*?\*/)+", re.DOTALL)

READONLY_ERROR = (
    "Only read-only queries are allowed (SELECT/WITH/DESCRIBE/SHOW/"
    "PRAGMA/EXPLAIN/SUMMARIZE/VALUES/TABLE/FROM/PIVOT/UNPIVOT). "
    "Run `queria docs show reference/cli` for what `queria sql` accepts."
)

MULTI_STATEMENT_ERROR = (
    "Only one statement per query (found {count}). Combine them into one "
    "query with UNION ALL, or run each statement as a separate command. "
    "Run `queria docs show reference/cli` for what `queria sql` accepts."
)

_parser_lock = threading.Lock()
_parser: duckdb.DuckDBPyConnection | None = None


def statement_count(sql: str) -> int | None:
    """Return how many statements ``sql`` holds, or ``None`` if it won't parse."""
    global _parser
    try:
        with _parser_lock:
            if _parser is None:
                _parser = duckdb.connect()
            return len(_parser.extract_statements(sql))
    except Exception:
        return None


_CATALOG_VIEW_RE = re.compile(
    r"\b(?:information_schema|pg_catalog|pg_tables"
    r"|duckdb_(?:databases|schemas|tables|views|columns)"
    r"|show\s+(?:all\s+)?tables)\b",
    re.IGNORECASE,
)

CATALOG_VIEW_NOTE = (
    "information_schema, duckdb_tables() and SHOW ALL TABLES list only the "
    "datasets already attached, and a dataset attaches when a query names one "
    "of its tables (<dataset>.<schema>.<table>). SHOW TABLES lists only the "
    "default in-memory database, so it stays empty even then."
)


def reads_catalog_views(sql: str) -> bool:
    """Whether ``sql`` asks DuckDB's catalog views what is attached."""
    return _CATALOG_VIEW_RE.search(sql) is not None


_METADATA_NAMES = ("/metadata.db", "/ducklake.duckdb")
_METADATA = "metadata.db"
_REST_RE = re.compile(r"^(.+/datasets/[^/?]+/[^/?]+)/rest$")
_VERSION_LIST = "datapackage.json"
_NUMBER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _data_path(catalog_url: str) -> str:
    return catalog_url.split("?", 1)[0].rpartition("/")[0] + "/tables/"


class RateLimitError(RuntimeError):
    """Raised when the storage responds with HTTP 429 (rate limited)."""


RATE_LIMIT_MESSAGE = (
    "Rate limit reached. Run `queria login` to get an API token and raise "
    "the limit (or create one at https://queria.io/profile/api-keys and run "
    "`queria auth set-token <token>`). Expired tokens are renewed by "
    "`queria login` as well. `queria login` needs a person at a terminal; "
    "an agent should ask the user to run it, or read `queria docs show "
    "authentication` for the ways to supply a token unattended."
)

_HTTP_429_RE = re.compile(r"\b429\b")


def _raise_if_rate_limited(exc: duckdb.Error) -> None:
    if getattr(exc, "status_code", None) == 429 or (
        isinstance(exc, duckdb.IOException) and _HTTP_429_RE.search(str(exc))
    ):
        raise RateLimitError(RATE_LIMIT_MESSAGE) from exc


class NoSuchDatasetError(RuntimeError):
    """Raised when the storage has no dataset by that name."""

    def __init__(self, dataset: str, message: str | None = None) -> None:
        super().__init__(message or no_such_dataset_message(dataset, []))
        self.dataset = dataset
        self.suggested = message is not None


_PROBE_TIMEOUT_S = 10

_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def _dataset_exists(
    storage: str, dataset: str, *, user_agent: str, token: str | None
) -> bool | None:
    path = f"{storage}/{dataset}/{_METADATA}"
    if path.startswith(("http://", "https://")):
        return _http_exists(path, user_agent=user_agent, token=token)
    if _URL_RE.match(path):
        return None
    return os.path.isfile(path)


def _origin(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.netloc


class _KeepTokenOnHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _origin(newurl) != _origin(req.full_url):
            new.headers.pop("Authorization", None)
        return new


_PROBE_OPENER = urllib.request.build_opener(_KeepTokenOnHost)


def _http_exists(url: str, *, user_agent: str, token: str | None) -> bool | None:
    headers = {"User-Agent": user_agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, method="HEAD", headers=headers)
    try:
        with _PROBE_OPENER.open(request, timeout=_PROBE_TIMEOUT_S) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        return False if exc.code == 404 else None
    except Exception:
        return None


def version() -> str:
    """Return the installed queria package version."""
    try:
        from importlib.metadata import version as _pkg_version

        return _pkg_version("queria")
    except Exception:
        return "0.0.0"


def affiliation() -> str | None:
    """Who this run belongs to, or ``None`` when it does not say."""
    value = os.environ.get("QUERIA_AFFILIATION")
    from_env = value is not None
    if not from_env:
        stored = auth.read_config().get("affiliation")
        value = stored if isinstance(stored, str) else None
    if value is None:
        return None
    value = value.strip().lower()
    if _AFFILIATION_RE.match(value):
        return value
    if value and value not in _rejected_affiliations:
        _rejected_affiliations.add(value)
        source = "QUERIA_AFFILIATION" if from_env else "affiliation in the config file"
        print(
            f"warning: ignoring {source}: {value!r} is not a short label "
            f"(lowercase letters, digits and dashes, up to 32 characters). "
            f"This run counts as unaffiliated.",
            file=sys.stderr,
        )
    return None


ENV_EXTRA_HEADERS = "QUERIA_EXTRA_HEADERS"

_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

_FRAMING_HEADERS = frozenset({"content-length", "transfer-encoding", "connection"})


def extra_headers() -> dict[str, str]:
    """Headers from ``QUERIA_EXTRA_HEADERS`` to send to the queria.io API."""
    lines = (os.environ.get(ENV_EXTRA_HEADERS) or "").splitlines()
    pairs = [line.partition(":") for line in lines if line.strip()]
    seen: set[str] = set()
    for name, sep, value in pairs:
        if not sep or not _HEADER_NAME_RE.match(name.strip()):
            raise ValueError(
                f"{ENV_EXTRA_HEADERS}: each line must be `Name: value`"
            )
        key = name.strip().lower()
        if key in _FRAMING_HEADERS:
            raise ValueError(
                f"{ENV_EXTRA_HEADERS}: {name.strip()} is set by the HTTP client "
                f"and cannot be given here"
            )
        if key in seen:
            raise ValueError(
                f"{ENV_EXTRA_HEADERS}: {name.strip()} is given more than once"
            )
        seen.add(key)
        try:
            value.strip().encode("ascii")
        except UnicodeEncodeError:
            raise ValueError(
                f"{ENV_EXTRA_HEADERS}: the value of {name.strip()} must be ASCII"
            ) from None
    return {name.strip(): value.strip() for name, _, value in pairs}


class _KeepExtraHeadersOnHost(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _origin(newurl) != _origin(req.full_url):
            extra = {name.lower() for name in extra_headers()}
            for name in [k for k in new.headers if k.lower() in extra]:
                del new.headers[name]
        return new


_API_OPENER = urllib.request.build_opener(_KeepExtraHeadersOnHost)


def open_api(request: urllib.request.Request, *, timeout: float):  # type: ignore[no-untyped-def]
    """``urlopen`` for a request that carries ``extra_headers()``."""
    return _API_OPENER.open(request, timeout=timeout)


def user_agent_for(product: str) -> str:
    """The name a run goes by, as ``product/version (aff=...)``."""
    base = f"{product}/{version()}"
    who = affiliation()
    return f"{base} (aff={who})" if who else base


def is_read_only(sql: str) -> bool:
    """Advisory check that ``sql`` looks like a read-only statement."""
    return bool(_READONLY_RE.match(_LEADING_NOISE_RE.sub("", sql, count=1)))


def _check_duckdb_version() -> None:
    parts = []
    for chunk in duckdb.__version__.split(".")[:3]:
        m = re.match(r"\d+", chunk)
        parts.append(int(m.group()) if m else 0)
    if tuple(parts) < MIN_DUCKDB:
        want = ".".join(str(n) for n in MIN_DUCKDB)
        raise RuntimeError(
            f"duckdb >= {want} is required to read Queria's catalogs "
            f"(found {duckdb.__version__}). Upgrade with: "
            f"pip install 'duckdb>={want}'"
        )


class Connection:
    """Read-only connection to Queria's public catalogs."""

    def __init__(
        self,
        storage: str = DEFAULT_STORAGE,
        *,
        user_agent: str | None = None,
        token: str | None = None,
        api_url: str | None = None,
    ) -> None:
        _check_duckdb_version()
        self.storage = storage.rstrip("/")
        config = {"custom_user_agent": user_agent or user_agent_for("queria-python")}
        self._user_agent = config["custom_user_agent"]
        self._token = token
        self._api_url = api_url
        self._con = duckdb.connect(config=config)
        self._con.execute("INSTALL ducklake; LOAD ducklake;")
        self._con.execute("INSTALL httpfs; LOAD httpfs;")
        self._extensions: set[str] = set()
        if token is not None:
            auth.validate_token(token)
            self._con.execute(
                "CREATE SECRET queria_auth (TYPE http, "
                f"BEARER_TOKEN '{token}', SCOPE '{_quote(self.storage)}')"
            )
        self._attached: dict[str, str] = {}
        self._urls: dict[str, str] = {}
        self._roots: dict[str, tuple[str, str | None]] = {}
        self._dependencies: dict[str, dict[str, dict[str, str]]] = {}

    def attach(
        self, dataset: str, alias: str | None = None, version: str | None = None
    ) -> None:
        """Attach a dataset by name (idempotent)."""
        name = dataset.rpartition("/")[2]
        alias = alias or name
        _validate_ident(name)
        _validate_ident(alias)
        if version is not None:
            _validate_version(version)
        spelled = dataset if version is None else f"{dataset}@{version}"
        if self._attached.get(alias) == spelled:
            return
        catalog_url = self._catalog_url(dataset) if self._resolves_names() else None
        resolved = catalog_url is not None
        if catalog_url is None:
            catalog_url = f"{self.storage}/{name}/{_METADATA}"
        rest = _REST_RE.match(catalog_url)
        if rest is not None:
            self._attach_iceberg(alias, spelled, f"{rest.group(1)}/", dataset, version)
            return
        data_path = _data_path(catalog_url)
        root = _fdl_root(catalog_url)
        if version is not None:
            catalog_url = catalog_url_at(catalog_url, version)
        if self._already_attached(alias, catalog_url, spelled, dataset):
            return
        if version is not None and not catalog_url.startswith(("http://", "https://")):
            raise ValueError(
                f"{spelled}: earlier versions are read from data.queria.io, "
                f"not from a local catalog ({self.storage})."
            )
        version_id = self._version_id(root, version) if root is not None else None
        if root is not None:
            self._check_pins(alias, root, version_id)
        try:
            self._con.execute(
                f"ATTACH 'ducklake:{catalog_url}' AS {alias} "
                f"(READ_ONLY, DATA_PATH '{data_path}', OVERRIDE_DATA_PATH true)"
            )
        except duckdb.Error as exc:
            _raise_if_rate_limited(exc)
            if not resolved:
                self._raise_if_missing(name, exc)
            if version is not None:
                self._raise_if_no_version(dataset, version, catalog_url, exc)
            raise
        self._attached[alias] = spelled
        self._urls[alias] = catalog_url
        if root is not None:
            self._roots[alias] = (root, version_id)

    def _already_attached(
        self, alias: str, catalog_url: str, spelled: str, dataset: str
    ) -> bool:
        attached_url = self._urls.get(alias)
        if attached_url is None or attached_url == catalog_url:
            return attached_url is not None
        raise ValueError(
            f"{alias!r} is already attached, from "
            f"{self._attached[alias]!r}. Give one of them another "
            f"name: --datasets '{spelled} as <alias>' "
            f"(attach({dataset!r}, alias=...) in Python)."
        )

    def _attach_iceberg(
        self, alias: str, spelled: str, root: str, dataset: str, version: str | None
    ) -> None:
        """Attach a dataset published as an Iceberg REST catalog, one per version."""
        endpoint = f"{root}rest/{self._commit_of(root, dataset, version)}"
        if self._already_attached(alias, endpoint, spelled, dataset):
            return
        self._load("iceberg")
        # `<dataset>.<table>` reads the schema main, as in a DuckLake catalog. DuckDB
        # refuses to attach when the default schema is not there
        listed = _read_json(self._read_text(f"{endpoint}/v1/namespaces"))
        schemas = listed.get("namespaces") if isinstance(listed, dict) else None
        default = ", DEFAULT_SCHEMA 'main'" if ["main"] in (schemas or []) else ""
        try:
            self._con.execute(
                f"ATTACH '{alias}' AS {alias} (TYPE iceberg, ENDPOINT '{_quote(endpoint)}', "
                f"AUTHORIZATION_TYPE 'none', ACCESS_DELEGATION_MODE 'none'{default})"
            )
        except duckdb.Error as exc:
            _raise_if_rate_limited(exc)
            raise
        self._attached[alias] = spelled
        self._urls[alias] = endpoint

    def _commit_of(self, root: str, dataset: str, version: str | None) -> str:
        """The commit ID of a version (its number or commit ID), or of the latest one."""
        if version is not None:
            _validate_version(version)
        published = _read_json(self._read_text(f"{root}{_VERSION_LIST}"))
        entries = published.get("resources") if isinstance(published, dict) else None
        entries = entries if isinstance(entries, list) else []
        releases = [
            entry
            for entry in entries
            if isinstance(entry, dict)
            and _NUMBER_RE.match(_release_number(entry))
            and _VERSION_ID_RE.match(str(entry.get("fdl:commit")))
        ]
        if version is None:
            # Skipping an entry could return an earlier version as the latest one
            if len(releases) != len(entries):
                raise ValueError(
                    f"{dataset} lists a version this release of queria cannot read. "
                    "Upgrade queria, or name a version: "
                    f"`queria dataset versions {dataset}` lists them."
                )
            readable = [
                r for r in releases if not (r.get("fdl:withdrawn") or r.get("fdl:expired"))
            ]
            if not readable:
                raise NoSuchDatasetError(dataset, f"{dataset} has no published version.")
            return max(readable, key=_version_number)["fdl:commit"]
        for release in releases:
            if version in (_release_number(release), release["fdl:commit"]):
                if release.get("fdl:withdrawn") or release.get("fdl:expired"):
                    raise ValueError(f"{dataset}@{version} is past retention or withdrawn.")
                return release["fdl:commit"]
        raise ValueError(_no_version_message(dataset, version))

    def _load(self, extension: str) -> None:
        if extension not in self._extensions:
            self._con.execute(f"INSTALL {extension}; LOAD {extension};")
            if extension == "spatial":
                # DuckDB 2.0 refuses ST_Distance_Sphere and the like until the axis
                # order is set. Latitude first is what DuckDB 1.5 did
                self._con.execute("SET GLOBAL geometry_always_xy = false")
            self._extensions.add(extension)

    def _attach_dependency(self, alias: str, url: str, version: str | None) -> None:
        root = url if url.endswith("/") else f"{url}/"
        version_id = version or self._ref_version(root, "HEAD")
        record = _read_json(self._read_text(f"{root}versions/{version_id}/version.json"))
        if not isinstance(record, dict) or record.get("id") != version_id:
            raise ValueError(f"{alias}: {root} has no version {version_id!r} to read")
        if self._read_text(f"{root}versions/{version_id}/expired.json") is not None:
            raise ValueError(
                f"{alias}: version {version_id!r} of {root} is past retention or withdrawn"
            )
        catalog_url = f"{root}versions/{version_id}/{_METADATA}"
        self._check_pins(alias, root, version_id)
        self._con.execute(
            f"ATTACH 'ducklake:{_quote(catalog_url)}' AS {alias} "
            f"(READ_ONLY, DATA_PATH '{_quote(root)}tables/', OVERRIDE_DATA_PATH true)"
        )
        self._attached[alias] = f"{root}@{version_id}"
        self._urls[alias] = catalog_url
        self._roots[alias] = (root, version_id)

    def _version_id(self, root: str, version: str | None) -> str | None:
        if version is not None and _VERSION_ID_RE.match(version):
            return version
        try:
            return self._ref_version(root, f"refs/tags/{version}" if version else "HEAD")
        except (ValueError, OSError):
            return None

    def _check_pins(self, alias: str, root: str, version_id: str | None) -> None:
        attaching = (root, version_id)
        pins = self._read_dependencies(root, version_id) if version_id else {}
        for name, entry in pins.items():
            if name in self._roots and not self._same(self._roots[name], entry):
                raise ValueError(
                    f"The views of {alias!r} read {name!r} at "
                    f"{_pin_text(entry)}, but {name!r} is attached from "
                    f"{self._attached[name]!r}. Give that one another name "
                    "(as <alias>), or read them on separate connections."
                )
        for other in self._roots:
            entry = self._dependencies_of(other).get(alias)
            if entry is not None and not self._same(attaching, entry):
                raise ValueError(
                    f"The views of {other!r} read {alias!r} at "
                    f"{_pin_text(entry)}, not this one. Give it another name: "
                    f"as <alias>."
                )
        if version_id is not None:
            self._dependencies[alias] = pins

    def _same(self, attached: tuple[str, str | None], entry: dict[str, str]) -> bool:
        root, version_id = attached
        if root != entry["url"]:
            return False
        pinned = entry.get("version") or self._version_id(entry["url"], None)
        return version_id is None or pinned is None or pinned == version_id

    def _ref_version(self, root: str, ref: str) -> str:
        for _ in range(2):
            text = (self._read_text(f"{root}{ref}") or "").strip()
            if not text.startswith("ref: "):
                break
            ref = text[len("ref: "):]
        if not _VERSION_RE.match(text):
            raise ValueError(f"{root}{ref} does not name a version")
        return text

    def _dependency(self, name: str) -> tuple[str, str | None] | None:
        found: dict[tuple[str, str | None], str] = {}
        for alias in list(self._roots):
            for dep_name, entry in self._dependencies_of(alias).items():
                if dep_name == name:
                    found[(entry["url"], entry.get("version"))] = alias
        if len(found) > 1:
            readers = ", ".join(sorted(found.values()))
            raise ValueError(
                f"{readers} read {name!r} at different versions; attach them "
                "on separate connections."
            )
        return next(iter(found), None)

    def _dependencies_of(self, alias: str) -> dict[str, dict[str, str]]:
        if alias in self._dependencies:
            return self._dependencies[alias]
        root, version_id = self._roots[alias]
        if version_id is None:
            return {}
        deps = self._read_dependencies(root, version_id)
        self._dependencies[alias] = deps
        return deps

    def _read_dependencies(self, root: str, version_id: str) -> dict[str, dict[str, str]]:
        try:
            data = _read_json(self._read_text(f"{root}versions/{version_id}/tables.json"))
        except OSError:
            return {}
        remote = root.startswith(("http://", "https://"))
        deps: dict[str, dict[str, str]] = {}
        raw = data.get("dependencies") if isinstance(data, dict) else None
        if isinstance(raw, dict):
            for dep_name, entry in raw.items():
                if not isinstance(entry, dict) or not _IDENT_RE.match(dep_name):
                    continue
                url = entry.get("url")
                dep_version = entry.get("version")
                if (
                    isinstance(url, str)
                    and url.endswith("/")
                    and (url.startswith(("http://", "https://")) or not remote)
                    and (
                        dep_version is None
                        or (isinstance(dep_version, str) and _VERSION_ID_RE.match(dep_version))
                    )
                ):
                    deps[dep_name] = entry
        return deps

    def _read_text(self, url: str) -> str | None:
        if not url.startswith(("http://", "https://")):
            try:
                with open(url, encoding="utf-8") as f:
                    return f.read()
            except OSError:
                return None
        headers = {"User-Agent": self._user_agent}
        if self._token and url.startswith(f"{self.storage}/"):
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with _PROBE_OPENER.open(request, timeout=_PROBE_TIMEOUT_S) as response:
                return response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise RateLimitError(RATE_LIMIT_MESSAGE) from exc
            if exc.code == 404:
                return None
            raise

    def _resolves_names(self) -> bool:
        from queria import api

        return (
            self._api_url is not None
            or os.environ.get(api.ENV_API_URL) is not None
            or self.storage == DEFAULT_STORAGE
        )

    def _catalog_url(self, dataset: str) -> str | None:
        from queria import catalog as catalog_api

        client = catalog_api.Client(
            self._token, url=self._api_url, user_agent=self._user_agent
        )
        try:
            row = client.resolve(dataset)
        except catalog_api.CatalogError as exc:
            if getattr(exc, "unreachable", False):
                return None
            if not getattr(exc, "not_found", False):
                raise
            raise NoSuchDatasetError(dataset.rpartition("/")[2], str(exc)) from exc
        if row.get("pro_required") is True:
            raise catalog_api.CatalogError(f"{dataset}: {PRO_REQUIRED_MESSAGE}")
        if row.get("download_restricted") is True:
            raise catalog_api.CatalogError(f"{dataset}: {DOWNLOAD_RESTRICTED_MESSAGE}")
        url = str(row.get("catalog_url") or "")
        if not url:
            raise NoSuchDatasetError(dataset.rpartition("/")[2])
        return url

    def _raise_if_no_version(
        self, dataset: str, version: str, url: str, exc: duckdb.Error
    ) -> None:
        if not url.startswith(("http://", "https://")):
            return
        exists = _http_exists(url, user_agent=self._user_agent, token=self._token)
        if exists is False:
            raise ValueError(_no_version_message(dataset, version)) from exc

    def _raise_if_missing(self, dataset: str, exc: duckdb.Error) -> None:
        exists = _dataset_exists(
            self.storage, dataset, user_agent=self._user_agent, token=self._token
        )
        if exists is False:
            raise NoSuchDatasetError(dataset) from exc

    def sql(self, query: str) -> duckdb.DuckDBPyRelation:
        """Run a query, auto-attaching datasets it references."""
        try:
            for _ in range(MAX_AUTO_ATTACH):
                try:
                    return self._con.sql(query)
                except duckdb.Error as exc:
                    self._recover(exc)
            return self._con.sql(query)
        except duckdb.Error as exc:
            _raise_if_rate_limited(exc)
            raise

    def execute(self, query: str) -> None:
        """Execute a statement (e.g."""
        try:
            for _ in range(MAX_AUTO_ATTACH):
                try:
                    self._con.execute(query)
                    return
                except duckdb.Error as exc:
                    self._recover(exc)
            self._con.execute(query)
        except duckdb.Error as exc:
            _raise_if_rate_limited(exc)
            raise

    def _recover(self, exc: duckdb.Error) -> None:
        self._rollback()
        if self._load_hinted_extension(exc):
            return
        self._attach_missing(exc)

    def _rollback(self) -> None:
        try:
            self._con.execute("ROLLBACK")
        except duckdb.Error:
            pass

    def _load_hinted_extension(self, exc: duckdb.Error) -> bool:
        m = _HINTED_EXTENSION_RE.search(str(exc))
        if not m:
            return False
        name = m.group(1)
        if name not in _LAZY_EXTENSIONS or name in self._extensions:
            return False
        self._load(name)
        return True

    def _attach_missing(self, exc: duckdb.Error) -> None:
        m = _MISSING_CATALOG_RE.search(str(exc))
        if m:
            if m.group(1) in self._attached:
                raise exc
            dependency = self._dependency(m.group(1))
            if dependency is not None:
                self._attach_dependency(m.group(1), *dependency)
                return
            self.attach(m.group(1))
            return
        m = _MISSING_SCHEMA_RE.search(str(exc))
        if not m or m.group(1) in self._attached:
            raise exc
        dependency = self._dependency(m.group(1))
        if dependency is not None:
            self._attach_dependency(m.group(1), *dependency)
            return
        try:
            self.attach(m.group(1))
        except (duckdb.Error, NoSuchDatasetError):
            raise exc from None

    def interrupt(self) -> None:
        """Stop the query that is running, from another thread."""
        self._con.interrupt()

    def close(self) -> None:
        """Close the underlying duckdb connection."""
        self._con.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


def connect(
    storage: str = DEFAULT_STORAGE,
    *,
    user_agent: str | None = None,
    token: str | None = None,
    api_url: str | None = None,
) -> Connection:
    """Open a read-only connection to Queria's public catalogs."""
    return Connection(storage, user_agent=user_agent, token=token, api_url=api_url)


def parse_dataset_spec(spec: str) -> tuple[str, str | None, str | None]:
    """Split ``alice/sales@2025-final as s`` into the dataset, alias and version."""
    dataset, *alias = _AS_RE.split(spec.strip(), maxsplit=1)
    dataset, at, version = dataset.partition("@")
    return dataset, alias[0] if alias else None, version if at else None


def catalog_url_at(catalog_url: str, version: str) -> str:
    """The catalog URL of one version: ``?v=`` takes a version ID or a tag."""
    _validate_version(version)
    separator = "&" if "?" in catalog_url else "?"
    return f"{catalog_url}{separator}v={urllib.parse.quote(version, safe='/')}"


def _fdl_root(catalog_url: str) -> str | None:
    base = catalog_url.split("?", 1)[0]
    for suffix in _METADATA_NAMES:
        if base.endswith(suffix):
            return base[: -len(suffix)] + "/"
    return None


def _release_number(release: dict[str, Any]) -> str:
    """The version number of an entry: `fdl:version`, or `name` where there is none."""
    return str(release["fdl:version"] if "fdl:version" in release else release.get("name"))


def _version_number(release: dict[str, Any]) -> tuple[int, ...]:
    return tuple(int(part) for part in _release_number(release).split("."))


def _no_version_message(dataset: str, version: str) -> str:
    return (
        f"{dataset!r} has no version or tag {version!r} ({dataset}@{version}). "
        f"`queria dataset versions {dataset}` lists its versions."
    )


def _pin_text(entry: dict[str, str]) -> str:
    return f"{entry['url']} @ {entry.get('version') or 'main'}"


def _read_json(text: str | None) -> object:
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _validate_version(version: str) -> None:
    if len(version) > _VERSION_MAX or not _VERSION_RE.match(version):
        raise ValueError(
            f"invalid version: {version!r} (a version ID, or a tag such as 2025-final)"
        )


def _validate_ident(name: str) -> None:
    if not _IDENT_RE.match(name):
        raise ValueError(f"invalid dataset/table name: {name!r}")


def _quote(value: str) -> str:
    return value.replace("'", "''")


def without_terminator(sql: str) -> str:
    """One statement up to its closing ``;``, to put inside parentheses."""
    # DuckDB counts token positions in bytes.
    raw = sql.encode()
    end = len(raw)
    for start, kind in reversed(duckdb.tokenize(sql)):
        if kind == duckdb.token_type.comment:
            continue
        if raw[start : start + 1] != b";":
            break
        end = start
    return raw[:end].decode()


def summarize_sql(table: str) -> str:
    """SQL summarizing a table (row count, min/max, null ratio per column)."""
    parts = table.split(".")
    if len(parts) == 2:
        parts = [parts[0], "main", parts[1]]
    if len(parts) != 3:
        raise ValueError(
            f"expected <dataset>.<schema>.<table> or <dataset>.<table> "
            f"(got {table!r})"
        )
    for part in parts:
        _validate_ident(part)
    return f"SUMMARIZE {'.'.join(parts)}"


_SUGGESTION_CUTOFF = 0.6
_MAX_SUGGESTIONS = 3


def _suggestions(name: str, candidates: Sequence[str]) -> list[str]:
    lowered = name.lower()
    contains = [c for c in candidates if lowered in c.lower()]
    close = difflib.get_close_matches(
        name, candidates, n=_MAX_SUGGESTIONS, cutoff=_SUGGESTION_CUTOFF
    )
    ordered = contains + [c for c in close if c not in contains]
    return ordered[:_MAX_SUGGESTIONS]


def _did_you_mean(name: str, candidates: Sequence[str]) -> str:
    found = _suggestions(name, candidates)
    return f" Did you mean: {', '.join(found)}?" if found else ""


def no_such_dataset_message(name: str, candidates: Sequence[str]) -> str:
    """The message for a dataset name that is not in the catalog."""
    return (
        f"No dataset named {name!r} in the catalog."
        + _did_you_mean(name, candidates)
        + " Run `queria list` to see every dataset."
    )


def no_such_table_message(
    dataset: str, table: str, candidates: Sequence[str]
) -> str:
    """The message for a table name that is not in a dataset."""
    return (
        f"Dataset {dataset!r} has no table named {table!r}."
        + _did_you_mean(table, candidates)
        + f" Run `queria schema {dataset}` to see its tables."
    )
