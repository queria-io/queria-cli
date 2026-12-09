"""Client for the dataset endpoints on queria.io."""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterator

from queria import core

DEFAULT_API_URL = "https://queria.io"
ENV_API_URL = "QUERIA_API_URL"

HANDLE_RE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")

_TIMEOUT_S = 60

_STREAM_TIMEOUT_S = 300

TRANSIENT_ATTEMPTS = 4

TRANSIENT_BACKOFF_S = 2.0

_sleep = time.sleep

def validate_name(value: str) -> str:
    """Check a dataset name, and return it."""
    if not NAME_RE.match(value or ""):
        raise ApiError(
            f"{value!r} is not a usable dataset name: lowercase letters, digits "
            f"and underscores only, starting with a letter, 2-63 characters. "
            f"A dataset is attached under its own name, and `-` cannot be "
            f"written there (`ATTACH ... AS raw-data` does not parse)."
        )
    return value


def validate_handle(value: str) -> str:
    """Check a handle, and return it."""
    if not HANDLE_RE.match(value or ""):
        raise ApiError(
            f"{value!r} is not a usable handle: lowercase letters, digits and "
            f"hyphens only, starting with a letter, 2-63 characters. "
            f"Handles use `-` where dataset names use `_`."
        )
    return value


def public_url(storage: str, handle: str, name: str) -> str:
    """Where a dataset is served from."""
    return f"{storage.rstrip('/')}/datasets/{handle}/{name}"


def parse_slug(value: str) -> tuple[str, str]:
    """`alice/sales` -> `('alice', 'sales')`."""
    handle, sep, name = (value or "").partition("/")
    if not sep:
        raise ApiError(f"expected <handle>/<name> (got {value!r})")
    return validate_handle(handle), validate_name(name)


class ApiError(RuntimeError):
    """A request to queria.io failed."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        code: str | None = None,
        findings: list[dict[str, Any]] | None = None,
        payload: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.findings = findings or []
        self.payload = payload


class AmbiguousDatasetError(ApiError):
    """A bare dataset name matched in more than one of your accounts."""


@dataclass(frozen=True)
class Dataset:
    """A dataset container as queria.io describes it."""

    handle: str
    name: str
    visibility: str = "private"
    status: str = "active"
    public_url: str = ""

    @property
    def slug(self) -> str:
        return f"{self.handle}/{self.name}"

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Dataset:
        return cls(
            handle=str(data.get("handle", "")),
            name=str(data.get("name", "")),
            visibility=str(data.get("visibility", "private")),
            status=str(data.get("status", "active")),
            public_url=str(data.get("public_url") or "").rstrip("/"),
        )


def base_url() -> str:
    return (os.environ.get(ENV_API_URL) or DEFAULT_API_URL).rstrip("/")


class Client:
    """Calls the dataset endpoints with an API token."""

    def __init__(
        self, token: str, *, url: str | None = None, anonymous: bool = False
    ) -> None:
        if not token and not anonymous:
            raise ApiError(
                "no API token. Run `queria login` first, or set QUERIA_TOKEN."
            )
        self.token = token
        self.url = (url or base_url()).rstrip("/")

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None = None,
    ) -> Any:
        try:
            extra = core.extra_headers()
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        attempts = TRANSIENT_ATTEMPTS if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            try:
                return self._send(method, path, body, extra)
            except ApiError as exc:
                if attempt == attempts or not _is_transient(exc):
                    raise
                _sleep(TRANSIENT_BACKOFF_S * 2 ** (attempt - 1))
        raise AssertionError("unreachable")  # pragma: no cover

    def _build(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None,
        extra: dict[str, str],
        *,
        accept: str,
    ) -> urllib.request.Request:
        raw = isinstance(body, bytes)
        data = body if raw else json.dumps(body).encode() if body is not None else None
        return urllib.request.Request(
            f"{self.url}{path}",
            data=data,
            headers={
                **extra,
                "Content-Type": "application/octet-stream" if raw else "application/json",
                "Accept": accept,
                "User-Agent": core.user_agent_for("queria-cli"),
                **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
            },
            method=method,
        )

    def _send(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None,
        extra: dict[str, str],
    ) -> Any:
        request = self._build(method, path, body, extra, accept="application/json")
        try:
            with core.open_api(request, timeout=_TIMEOUT_S) as response:
                status = response.status
                payload = response.read()
        except urllib.error.HTTPError as exc:
            raise _from_http_error(exc, method, path) from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            http.client.HTTPException,
        ) as exc:
            raise ApiError(f"could not reach {self.url} ({exc})") from exc
        if not payload:
            return {}
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ApiError(
                f"{path}: the server did not return JSON", status=status
            ) from exc


    def list_datasets(self, owner: str | None = None, *, shared: bool = False) -> list[Dataset]:
        params = {"owner": owner} if owner else {"shared": "1"} if shared else {}
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        payload = self._request("GET", f"/api/datasets{query}")
        items = payload.get("datasets", payload) if isinstance(payload, dict) else payload
        return [Dataset.from_json(item) for item in items or []]

    def find_dataset(self, name: str, handle: str | None = None) -> Dataset | None:
        """The one dataset of yours with this name, or None."""
        matches = [d for d in self.list_datasets() if d.name == name]
        if handle is not None:
            matches = [d for d in matches if d.handle == handle]
        if len(matches) > 1:
            slugs = ", ".join(sorted(d.slug for d in matches))
            raise AmbiguousDatasetError(
                f"{name!r} is the name of more than one of your datasets "
                f"({slugs}). Say which one, as <handle>/<name>."
            )
        return matches[0] if matches else None

    def create_dataset(
        self, name: str, *, visibility: str = "private", owner: str | None = None
    ) -> Dataset:
        """Make a dataset."""
        body: dict[str, object] = {"name": name, "visibility": visibility}
        if owner is not None:
            body["owner"] = owner
        payload = self._request("POST", "/api/datasets", body)
        return Dataset.from_json(payload.get("dataset", payload))

    def update_dataset(self, handle: str, name: str, *, visibility: str) -> Dataset:
        payload = self._request(
            "PATCH", f"/api/datasets/{handle}/{name}", {"visibility": visibility}
        )
        return Dataset.from_json(payload.get("dataset", payload))

    def delete_dataset(self, handle: str, name: str) -> bool:
        """Delete the dataset, and say whether its objects are gone."""
        payload = self._request("DELETE", f"/api/datasets/{handle}/{name}")
        return bool(payload.get("purged", True))


    def create_report(
        self,
        slug: str,
        source: str,
        *,
        owner: str | None = None,
        visibility: str | None = None,
    ) -> dict[str, Any]:
        """Make a report."""
        body: dict[str, object] = {"slug": slug, "source": source}
        if owner is not None:
            body["owner"] = owner
        if visibility is not None:
            body["visibility"] = visibility
        return self._request("POST", "/api/reports", body).get("report", {})

    def update_report(
        self,
        handle: str,
        slug: str,
        *,
        source: str | None = None,
        visibility: str | None = None,
    ) -> dict[str, Any]:
        """Change a report."""
        body: dict[str, object] = {}
        if source is not None:
            body["source"] = source
        if visibility is not None:
            body["visibility"] = visibility
        return self._request("PATCH", f"/api/reports/{handle}/{slug}", body).get("report", {})

    def put_report_image(self, handle: str, slug: str, name: str, data: bytes) -> dict[str, Any]:
        """Upload an image the report's Markdown shows by name."""
        path = f"/api/reports/{handle}/{slug}/images/{urllib.parse.quote(name)}"
        return self._request("PUT", path, data).get("image", {})

    def get_report(self, handle: str, slug: str) -> dict[str, Any]:
        return self._request("GET", f"/api/reports/{handle}/{slug}").get("report", {})

    def list_reports(self, owner: str | None = None) -> list[dict[str, Any]]:
        """Every report, following `next_cursor` (the server sends 100 at a time)."""
        reports: list[dict[str, Any]] = []
        params = {"owner": owner} if owner else {}
        while True:
            query = f"?{urllib.parse.urlencode(params)}" if params else ""
            payload = self._request("GET", f"/api/reports{query}")
            reports.extend(payload.get("reports", []))
            cursor = payload.get("next_cursor")
            if not cursor or cursor == params.get("cursor"):
                return reports
            params = {**params, "cursor": cursor}


    def list_stars(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/stars").get("stars", [])

    def set_star(self, kind: str, ref: str, starred: bool) -> dict[str, Any]:
        """Star or unstar."""
        return self._request(
            "PUT", "/api/stars", {"type": kind, "ref": ref, "starred": starred}
        )

    def list_following(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/follows").get("following", [])

    def set_follow(self, handle: str, following: bool) -> dict[str, Any]:
        return self._request("PUT" if following else "DELETE", f"/api/follows/{handle}")

    def list_comments(self, handle: str, slug: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/api/reports/{handle}/{slug}/comments").get(
            "comments", []
        )

    def delete_comment(self, comment_id: str) -> None:
        self._request("DELETE", f"/api/comments/{urllib.parse.quote(comment_id, safe='')}")

    def features(self) -> dict[str, Any]:
        return self._request("GET", "/api/user/features")

    def request(self, method: str, path: str, body: Any = None) -> Any:
        """Any endpoint, for `queria api`."""
        return self._request(method, path, body)

    def stream(self, path: str, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """POST, then yield each server-sent event (`data: {...}`) as it arrives."""
        try:
            extra = core.extra_headers()
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        request = self._build("POST", path, body, extra, accept="text/event-stream")
        try:
            response = core.open_api(request, timeout=_STREAM_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            raise _from_http_error(exc, "POST", path) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            raise ApiError(f"could not reach {self.url} ({exc})") from exc
        try:
            with response:
                for raw in response:
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if line.startswith("data: "):
                        yield json.loads(line[len("data: ") :])
        except (TimeoutError, ConnectionError, http.client.HTTPException) as exc:
            raise ApiError(f"the answer from {self.url} was cut off ({exc})") from exc
        except json.JSONDecodeError as exc:
            raise ApiError(f"{path}: the server sent an event that is not JSON") from exc

    def delete_report(self, handle: str, slug: str) -> None:
        self._request("DELETE", f"/api/reports/{handle}/{slug}")


def _is_transient(exc: ApiError) -> bool:
    return exc.status is None or exc.status >= 500


def _from_http_error(
    exc: urllib.error.HTTPError, method: str, path: str
) -> ApiError:
    code = None
    findings: list[dict[str, Any]] = []
    message = ""
    try:
        payload = json.load(exc)
    except (json.JSONDecodeError, OSError, ValueError):
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            message = str(error.get("message") or "")
        elif isinstance(error, str):
            message = error
        raw_findings = payload.get("findings")
        if isinstance(raw_findings, list):
            findings = [item for item in raw_findings if isinstance(item, dict)]
    detail = message or code or f"HTTP {exc.code}"
    return ApiError(
        f"{method} {path} failed: {detail}",
        status=exc.code,
        code=code,
        findings=findings,
        payload=payload,
    )
