
from __future__ import annotations

import functools
import hashlib
import json
import os
import socket
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import duckdb
import pytest

from queria import api, core


@pytest.fixture(autouse=True)
def isolate_auth(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.delenv("FDL_CONFIG", raising=False)
    monkeypatch.setenv("FDL_CREDENTIALS_FILE", str(tmp_path / "fdl" / "credentials.toml"))
    for name in [key for key in os.environ if key.startswith(("QUERIA_", "AWS_"))]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_URL", raising=False)
    monkeypatch.delenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", raising=False)
    monkeypatch.setenv("QUERIA_NO_TELEMETRY", "1")
    monkeypatch.setattr(core, "_rejected_affiliations", set())


_LOCAL_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0", "::", ""})


class NetworkBlocked(BaseException):
    pass


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    setattr(item, f"_report_{report.when}", report)
    return report


@pytest.fixture(autouse=True)
def block_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    if request.node.get_closest_marker("network"):
        yield
        return

    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo
    blocked: list[str] = []

    def check(host: object) -> None:
        if host is None or str(host) in _LOCAL_HOSTS:
            return
        message = (
            f"{request.node.nodeid} tried to reach {host!r}. Point it at a stub "
            f"on loopback, or mark it `network` if it really means production."
        )
        blocked.append(message)
        raise NetworkBlocked(message)

    def connect(self: socket.socket, address: object):
        if isinstance(address, tuple):
            check(address[0])
        return real_connect(self, address)

    def getaddrinfo(host, port, *args, **kwargs):
        check(host)
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    yield

    reports = (
        getattr(request.node, "_report_setup", None),
        getattr(request.node, "_report_call", None),
    )
    if blocked and not any(r is not None and not r.passed for r in reports):
        pytest.fail("\n".join(dict.fromkeys(blocked)), pytrace=False)


def _attach_writable(con: duckdb.DuckDBPyConnection, root: str, alias: str) -> None:
    con.execute(
        f"ATTACH 'ducklake:{root}/{alias}/metadata.db' AS {alias} "
        f"(DATA_PATH '{root}/{alias}/tables/')"
    )


@pytest.fixture(scope="session")
def storage(tmp_path_factory: pytest.TempPathFactory) -> str:
    root = tmp_path_factory.mktemp("storage")
    (root / "demo").mkdir()

    con = duckdb.connect()
    con.execute("INSTALL ducklake; LOAD ducklake;")

    _attach_writable(con, str(root), "demo")
    con.execute("""
        CREATE TABLE demo.main.numbers AS
        SELECT * FROM (VALUES
            (1, 'one'), (2, 'two'), (3, 'three')
        ) t(n, label)
    """)
    con.execute("DETACH demo")
    con.close()

    return str(root)


HANDLE = "alice"
PUBLIC_HOST = "https://data.queria.invalid"


class _ApiStub(BaseHTTPRequestHandler):
    def _transient_failure(self) -> bool:
        path = self.path.partition("?")[0]
        for suffix, left in self.server.transient_failures.items():
            if path.endswith(suffix) and left > 0:
                self.server.transient_failures[suffix] = left - 1
                self._error(503, "internal_error")
                return True
        return False

    def do_GET(self) -> None:  # noqa: N802
        path, _, raw_query = self.path.partition("?")
        query = urllib.parse.parse_qs(raw_query)
        self.server.gets.append({"path": path, "query": query})
        self.server.headers_seen.append(dict(self.headers))
        if self._transient_failure():
            return
        if path == "/api/datasets":
            self._json(200, {"datasets": self.server.datasets})
            return
        if path == "/api/catalog/datasets":
            limit = int((query.get("limit") or ["50"])[0])
            offset = int((query.get("offset") or ["0"])[0])
            window = self.server.catalog[offset : offset + limit]
            self._json(
                200,
                {
                    "datasets": window,
                    "has_more": offset + len(window) < len(self.server.catalog),
                },
            )
            return
        if path == "/api/catalog/search":
            self._json(200, self.server.search_result)
            return
        if path == "/api/catalog/resolve":
            name = (query.get("name") or [""])[0]
            found = [row for row in self.server.catalog if row["name"] == name]
            if not found:
                self._error(404, "not_found")
                return
            self._json(200, {"dataset": found[0]})
            return
        if "/profiles/" in path and path.startswith("/api/catalog/datasets/"):
            profile = self.server.profiles.get(path)
            if isinstance(profile, int):
                self._error(profile, "refused")
                return
            self._json(200, {"profile": profile})
            return
        if path.startswith("/api/catalog/datasets/"):
            handle, _, name = path[len("/api/catalog/datasets/") :].partition("/")
            found = [
                row
                for row in self.server.catalog
                if row["handle"] == handle and row["name"] == name
            ]
            if not found:
                self._error(404, "not_found")
                return
            self._json(
                200,
                {
                    "dataset": found[0],
                    "declaration": self.server.declarations.get(name),
                },
            )
            return
        self._error(404, "not_found")

    def do_POST(self) -> None:  # noqa: N802
        body = self._body()
        self.server.calls.append((self.path, body))
        if self._transient_failure():
            return
        if self.path == "/api/catalog/search":
            self.server.headers_seen.append(dict(self.headers))
            self._json(200, self.server.search_result)
            return
        if self.path == "/api/datasets":
            if self.server.handle_required:
                self._error(409, "handle_required")
                return
            dataset = _dataset(body.get("name", ""), body.get("visibility", "private"))
            self.server.datasets.append(dataset)
            self._json(200, {"dataset": dataset})
            return
        self._error(404, "not_found")

    def do_PATCH(self) -> None:  # noqa: N802
        body = self._body()
        self.server.calls.append((self.path, body))
        dataset = dict(self.server.datasets[0])
        dataset["visibility"] = body.get("visibility", dataset["visibility"])
        self.server.datasets[0] = dataset
        self._json(200, {"dataset": dataset})

    def do_DELETE(self) -> None:  # noqa: N802
        self.server.calls.append((self.path, {}))
        self.server.datasets.clear()
        self.server.purge_rounds_left = max(0, self.server.purge_rounds_left - 1)
        self._json(200, {"ok": True, "purged": self.server.purge_rounds_left == 0})

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if not length:
            return {}
        return json.loads(self.rfile.read(length))

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, code: str) -> None:
        self._json(status, {"error": {"code": code, "message": code}})

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


def _dataset(name: str, visibility: str = "private") -> dict:
    return {
        "handle": HANDLE,
        "name": name,
        "full_name": f"{HANDLE}/{name}",
        "visibility": visibility,
        "status": "active",
        "public_url": f"{PUBLIC_HOST}/datasets/{HANDLE}/{name}",
        "data_path": f"{PUBLIC_HOST}/datasets/{HANDLE}/{name}/tables/",
        "catalog_etag": None,
    }


@pytest.fixture
def queria_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _ApiStub)
    server.datasets = [_dataset("sales")]
    server.catalog = [
        {
            "handle": HANDLE,
            "name": "demo",
            "qualified_name": f"{HANDLE}/demo",
            "title": "Demo dataset",
            "description": "Numbers for testing",
            "keywords": ["test"],
            "visibility": "public",
            "updated_at": "2026-07-31T00:00:00.000Z",
        }
    ]
    server.declarations = {"demo": _declaration()}
    server.profiles = {}
    server.search_result = {"query": "", "datasets": [], "entries": [], "has_more": False}
    server.calls = []
    server.gets = []
    server.headers_seen = []
    server.transient_failures = {}
    server.handle_required = False
    server.purge_rounds_left = 1
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    monkeypatch.setenv(
        api.ENV_API_URL, f"http://127.0.0.1:{server.server_address[1]}"
    )
    monkeypatch.setenv("QUERIA_TOKEN", "qk_testtoken123")
    yield server
    server.shutdown()
    server.server_close()


class _GatewayStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = self._respond()
        if body is not None:
            self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self._respond()

    def _respond(self) -> bytes | None:
        self.server.requested.append(self.path)
        self.server.methods.append(self.command)
        self.server.headers_seen.append(dict(self.headers))
        body = self.server.objects.get(self.path)
        if body is None:
            self.send_error(self.server.miss_status)
            return None
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", f'"{hashlib.md5(body).hexdigest()}"')
        self.end_headers()
        return body

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def gateway():
    server = HTTPServer(("127.0.0.1", 0), _GatewayStub)
    server.objects = {}
    server.miss_status = 404
    server.requested = []
    server.methods = []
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


def _declaration() -> dict:
    return {
        "spec_version": "0.1",
        "name": "demo",
        "title": "Demo dataset",
        "description": "Numbers for testing",
        "homepage": "https://example.com/demo",
        "repository": "https://github.com/example/demo",
        "update_frequency": "daily",
        "topics": ["test"],
        "licenses": [{"id": "CC-BY-4.0", "url": "https://example.com/license"}],
        "sources": [{"title": "Example", "url": "https://example.com/source"}],
        "schemas": [{"name": "main", "title": "Main"}],
        "tables": [
            {
                "schema": "main",
                "name": "numbers",
                "hidden": False,
                "title": "Numbers",
                "description": "A tiny numbers table",
                "columns": [
                    {"name": "n", "type": "INTEGER", "description": "The number"},
                    {"name": "label", "type": "VARCHAR", "description": "Its label"},
                ],
            },
            {
                "schema": "main",
                "name": "stg_numbers",
                "hidden": True,
                "columns": [{"name": "n", "type": "INTEGER"}],
            },
        ],
    }
