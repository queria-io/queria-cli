"""Reads the documentation published at docs.queria.io."""

from __future__ import annotations

import hashlib
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from queria import core

DEFAULT_DOCS_URL = "https://docs.queria.io"
ENV_DOCS_URL = "QUERIA_DOCS_URL"

LANGUAGES = ("en", "ja")

DEFAULT_LANGUAGE = "en"

ROOT_NAME = "index"

_INDEX_PATH = "/llms.txt"

INDEX_COLUMNS = ("name", "section", "title", "description")

_TIMEOUT_S = 30

_ENTRY_RE = re.compile(
    r"^-\s*\[(?P<title>[^\]]*)\]\((?P<url>[^)]+)\)\s*(?::\s*(?P<description>.*))?$"
)

_SECTION_RE = re.compile(r"^(?P<depth>#{2,3})\s+(?P<section>.+?)\s*$")


class DocsError(RuntimeError):
    """The documentation could not be read."""


class DocsNotFound(DocsError):
    """No such page."""


@dataclass(frozen=True)
class Entry:
    """One page in the index."""

    name: str
    section: str
    title: str
    description: str
    language: str


def base_url() -> str:
    return (os.environ.get(ENV_DOCS_URL) or DEFAULT_DOCS_URL).rstrip("/")


def normalize_name(raw: str) -> str:
    """Turn what a caller typed into the name the index uses."""
    name = raw.strip()
    if "://" in name:
        name = urllib.parse.urlsplit(name).path
    name = name.strip("/")
    if name.endswith(".md"):
        name = name[: -len(".md")]
    return name or ROOT_NAME


def split_language(name: str) -> tuple[str, str]:
    """Separate a page name from the language its path encodes."""
    if name == "en":
        return ROOT_NAME, "en"
    if name.startswith("en/"):
        return name[len("en/") :] or ROOT_NAME, "en"
    return name, "ja"


def _name_from_url(url: str) -> tuple[str, str]:
    return split_language(normalize_name(urllib.parse.urlsplit(url).path))


def parse_index(text: str) -> list[Entry]:
    """Read llms.txt into one entry per page, keeping the site's own order."""
    entries: list[Entry] = []
    section = subsection = ""
    seen: set[tuple[str, str]] = set()
    for line in text.splitlines():
        heading = _SECTION_RE.match(line)
        if heading:
            if len(heading.group("depth")) == 2:
                section, subsection = heading.group("section"), ""
            else:
                subsection = heading.group("section")
            continue
        match = _ENTRY_RE.match(line.strip())
        if not match:
            continue
        path = urllib.parse.urlsplit(match.group("url")).path
        if os.path.splitext(path)[1]:
            continue
        name, language = _name_from_url(match.group("url"))
        if (name, language) in seen:
            continue
        seen.add((name, language))
        entries.append(
            Entry(
                name=name,
                section=subsection or section,
                title=match.group("title").strip(),
                description=(match.group("description") or "").strip(),
                language=language,
            )
        )
    return entries


def _cache_dir() -> Path:
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return Path(root) / "queria" / "docs"


def _cache_file(url: str) -> Path:
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    return _cache_dir() / f"{digest}.md"


def _read_cache(url: str) -> tuple[str, float] | None:
    path = _cache_file(url)
    try:
        return path.read_text(encoding="utf-8"), path.stat().st_mtime
    except OSError:
        return None


def _write_cache(url: str, body: str) -> None:
    path = _cache_file(url)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    except OSError:
        pass


def _get(url: str) -> str:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "text/markdown, text/plain, */*",
            "User-Agent": core.user_agent_for("queria-cli"),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise DocsNotFound(url) from exc
        raise DocsError(f"could not read {url} (HTTP {exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise DocsError(f"could not reach {url} ({exc})") from exc


def fetch(path: str) -> tuple[str, float | None]:
    """Read ``path`` from the docs site."""
    url = f"{base_url()}{path}"
    try:
        body = _get(url)
    except DocsNotFound:
        raise
    except DocsError:
        cached = _read_cache(url)
        if cached is None:
            raise
        return cached[0], cached[1]
    _write_cache(url, body)
    return body, None


def index(language: str | None = None) -> tuple[list[Entry], float | None]:
    """The page index, optionally narrowed to one language."""
    text, cached_at = fetch(_INDEX_PATH)
    entries = parse_index(text)
    if not entries:
        raise DocsError(
            f"{base_url()}{_INDEX_PATH} did not look like a page index. "
            "Read the documentation at https://docs.queria.io/ instead."
        )
    if language is not None:
        entries = [e for e in entries if e.language == language]
    return entries, cached_at


def page(name: str, language: str = DEFAULT_LANGUAGE) -> tuple[str, float | None]:
    """One page's Markdown."""
    normalized, encoded = split_language(normalize_name(name))
    if encoded == "en":
        language = "en"
    prefix = "/en" if language == "en" else ""
    if normalized == ROOT_NAME:
        return fetch(f"{prefix}.md" if prefix else "/index.md")
    return fetch(f"{prefix}/{normalized}.md")


def not_found_message(name: str, candidates: list[str]) -> str:
    """What to say when a page name is not in the index."""
    return (
        f"No documentation page named {normalize_name(name)!r}."
        + core._did_you_mean(normalize_name(name), candidates)
        + " Run `queria docs list` to see every page."
    )
