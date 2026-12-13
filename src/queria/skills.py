"""Installs the agent skills Queria publishes at github.com/queria-io/skills."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import yaml

from queria import core

# The skills release this version of the CLI installs, and the digest of its
# files (`digest`). Update both with scripts/pin_skills.py <tag>.
SKILLS_TAG = "v0.8.1"
SKILLS_SHA256 = "8bb9af2ccac9a256467fb3cad1295bfab4f83fd21c9182cb4bbb1de8e4bc4905"
DEFAULT_SOURCE_URL = (
    f"https://github.com/queria-io/skills/archive/refs/tags/{SKILLS_TAG}.tar.gz"
)
ENV_SOURCE_URL = "QUERIA_SKILLS_URL"

_ARCHIVE_ROOT = "skills"

_TIMEOUT_S = 30

_MAX_DOWNLOAD_BYTES = 8 * 1024 * 1024
_MAX_FILE_BYTES = 1024 * 1024
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_FILES = 500

_NAME_RE = re.compile(r"\A[a-z0-9][a-z0-9._-]*\Z", re.IGNORECASE)

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(?P<body>.*?)\r?\n---[ \t]*\r?\n", re.DOTALL)

LIST_COLUMNS = ("name", "description")
INSTALL_COLUMNS = ("skill", "agent", "path", "status")

STATUS_INSTALLED = "installed"
STATUS_UPDATED = "updated"
STATUS_UNCHANGED = "unchanged"
STATUS_BLOCKED = "blocked"
STATUS_OCCUPIED = "occupied"
STATUS_SYMLINK = "symlink"


class SkillsError(RuntimeError):
    """The skills could not be read or written."""


class SkillsNotFound(SkillsError):
    """The archive is not there."""


@dataclass(frozen=True)
class Agent:
    """One agent, and the directory it reads skills from."""

    name: str
    label: str
    project: str
    user: str


AGENTS = (
    Agent("agents", "Agent Skills standard", ".agents/skills", ".agents/skills"),
    Agent("claude-code", "Claude Code", ".claude/skills", ".claude/skills"),
    Agent("codex", "Codex", ".agents/skills", ".agents/skills"),
    Agent("cursor", "Cursor", ".agents/skills", ".cursor/skills"),
    Agent("gemini-cli", "Gemini CLI", ".agents/skills", ".gemini/skills"),
    Agent("github-copilot", "GitHub Copilot", ".agents/skills", ".copilot/skills"),
    Agent("opencode", "OpenCode", ".agents/skills", ".config/opencode/skills"),
    Agent("pi", "Pi", ".pi/skills", ".pi/agent/skills"),
)

AGENT_NAMES = tuple(agent.name for agent in AGENTS)

_CLAUDE_MARKER = ".claude"


@dataclass(frozen=True)
class Skill:
    """One skill, as published: its directory name and the files under it."""

    name: str
    description: str
    files: dict[str, bytes]


@dataclass(frozen=True)
class Target:
    """A directory to install into, and the agent that asked for it."""

    agent: str
    path: Path


def source_url() -> str:
    return os.environ.get(ENV_SOURCE_URL) or DEFAULT_SOURCE_URL


def agent_named(name: str) -> Agent:
    for agent in AGENTS:
        if agent.name == name:
            return agent
    raise SkillsError(
        f"No agent named {name!r}. Known agents: {', '.join(AGENT_NAMES)}."
    )


def project_root(start: Path | None = None) -> Path:
    """The repository the caller is working in, or the directory they are in."""
    here = (start or Path.cwd()).resolve()
    for directory in (here, *here.parents):
        if (directory / ".git").exists():
            return directory
    return here


def default_agents(root: Path, home: Path) -> list[Agent]:
    """The agents to write for when the caller named none."""
    chosen = [agent_named("agents")]
    if (root / _CLAUDE_MARKER).is_dir() or (home / _CLAUDE_MARKER).is_dir():
        chosen.append(agent_named("claude-code"))
    return chosen


def targets_for(
    agents: list[Agent], *, global_scope: bool, root: Path, home: Path
) -> list[Target]:
    """Where each agent wants its skills, with duplicates folded together."""
    targets: list[Target] = []
    seen: dict[Path, Target] = {}
    for agent in agents:
        base = home if global_scope else root
        path = base / (agent.user if global_scope else agent.project)
        existing = seen.get(path)
        if existing is not None:
            merged = Target(f"{existing.agent}, {agent.name}", path)
            targets[targets.index(existing)] = merged
            seen[path] = merged
            continue
        target = Target(agent.name, path)
        seen[path] = target
        targets.append(target)
    return targets


def _cache_file(url: str) -> Path:
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    return Path(root) / "queria" / "skills" / f"{digest}.tar.gz"


def _read_cache(url: str) -> tuple[bytes, float] | None:
    path = _cache_file(url)
    try:
        return path.read_bytes(), path.stat().st_mtime
    except OSError:
        return None


def _write_cache(url: str, data: bytes) -> None:
    path = _cache_file(url)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    except OSError:
        pass


def _get(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/gzip, application/octet-stream, */*",
            "User-Agent": core.user_agent_for("queria-cli"),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
            data = response.read(_MAX_DOWNLOAD_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise SkillsNotFound(f"{url} is not there (HTTP 404)") from exc
        raise SkillsError(f"could not read {url} (HTTP {exc.code})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SkillsError(f"could not reach {url} ({exc})") from exc
    if len(data) > _MAX_DOWNLOAD_BYTES:
        raise SkillsError(
            f"{url} is larger than {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB, "
            "which is not what a set of skills looks like."
        )
    return data


def fetch() -> tuple[bytes, float | None]:
    """The published archive, and when the cached copy answered instead."""
    url = source_url()
    try:
        data = _get(url)
    except SkillsNotFound:
        raise
    except SkillsError:
        cached = _read_cache(url)
        if cached is None:
            raise
        return cached
    _write_cache(url, data)
    return data, None


def _member_path(name: str) -> tuple[str, str] | None:
    if name.startswith("/") or "\\" in name:
        return None
    parts = PurePosixPath(name).parts
    if len(parts) < 4 or parts[1] != _ARCHIVE_ROOT:
        return None
    if not all(_NAME_RE.match(part) for part in parts[2:]):
        return None
    return parts[2], "/".join(parts[3:])


def read_archive(data: bytes) -> dict[str, Skill]:
    """Every skill in the archive, keyed by the name it installs under."""
    files: dict[str, dict[str, bytes]] = {}
    total = 0
    count = 0
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except tarfile.TarError as exc:
        raise SkillsError(f"{source_url()} is not a readable archive ({exc})") from exc
    with archive:
        for member in archive:
            if not member.isfile():
                continue
            resolved = _member_path(member.name)
            if resolved is None:
                continue
            count += 1
            if count > _MAX_FILES:
                raise SkillsError(
                    f"{source_url()} holds more than {_MAX_FILES} files, "
                    "which is not what a set of skills looks like."
                )
            handle = archive.extractfile(member)
            if handle is None:
                continue
            body = handle.read(_MAX_FILE_BYTES + 1)
            if len(body) > _MAX_FILE_BYTES:
                raise SkillsError(
                    f"{member.name} in {source_url()} is larger than "
                    f"{_MAX_FILE_BYTES // 1024} KB."
                )
            total += len(body)
            if total > _MAX_TOTAL_BYTES:
                raise SkillsError(
                    f"{source_url()} expands to more than "
                    f"{_MAX_TOTAL_BYTES // (1024 * 1024)} MB."
                )
            skill, inner = resolved
            files.setdefault(skill, {})[inner] = body

    skills: dict[str, Skill] = {}
    for name in sorted(files):
        body = files[name].get("SKILL.md")
        if body is None:
            continue
        skills[name] = Skill(name, _description(body), files[name])
    if not skills:
        raise SkillsError(
            f"{source_url()} held no skills. Install them from "
            "https://github.com/queria-io/skills instead."
        )
    return skills


def _description(body: bytes) -> str:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return ""
    try:
        front = yaml.safe_load(match.group("body"))
    except yaml.YAMLError:
        return ""
    if not isinstance(front, dict):
        return ""
    value = front.get("description")
    return value.strip() if isinstance(value, str) else ""


def digest(skills: dict[str, Skill]) -> str:
    """SHA-256 over every file's path and SHA-256, so it does not depend on how
    the archive was packed."""
    lines = sorted(
        f"{name}/{path}\0{hashlib.sha256(body).hexdigest()}"
        for name, skill in skills.items()
        for path, body in skill.files.items()
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def verify(skills: dict[str, Skill]) -> dict[str, Skill]:
    """``skills`` if they are the release this CLI pins; a source set in
    QUERIA_SKILLS_URL is taken as it is."""
    if os.environ.get(ENV_SOURCE_URL) or digest(skills) == SKILLS_SHA256:
        return skills
    raise SkillsError(
        f"The skills at {DEFAULT_SOURCE_URL} do not match the ones this version of "
        "queria was released with, so nothing was installed. Update queria, or "
        "install the skills from https://github.com/queria-io/skills."
    )


def load() -> tuple[dict[str, Skill], float | None]:
    """Every published skill, and when the cached archive answered instead."""
    data, cached_at = fetch()
    return verify(read_archive(data)), cached_at


def not_found_message(name: str, candidates: list[str]) -> str:
    """What to say when a skill name is not among the published ones."""
    return (
        f"No skill named {name!r}."
        + core._did_you_mean(name, candidates)
        + " Run `queria skills list` to see every skill."
    )


_UNREADABLE = object()


def _installed_files(directory: Path) -> dict[str, object] | None:
    if not directory.exists():
        return None
    found: dict[str, object] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_dir():
            continue
        name = path.relative_to(directory).as_posix()
        try:
            found[name] = path.read_bytes()
        except OSError:
            found[name] = _UNREADABLE
    return found


def install(skill: Skill, directory: Path, *, force: bool) -> str:
    """Write ``skill`` under ``directory``, and say what that did."""
    destination = directory / skill.name
    if destination.is_symlink():
        return STATUS_SYMLINK
    existing = _installed_files(destination)
    if existing == {} and destination.is_dir():
        existing = None
    if existing is not None:
        if existing == skill.files:
            return STATUS_UNCHANGED
        if "SKILL.md" not in existing:
            return STATUS_OCCUPIED
        if not force:
            return STATUS_BLOCKED
    root = destination.resolve()
    try:
        if existing is not None:
            shutil.rmtree(destination)
        for relative, body in sorted(skill.files.items()):
            path = destination / relative
            if not path.resolve().is_relative_to(root):
                raise SkillsError(
                    f"{source_url()} holds a file that would be written "
                    f"outside {destination}: {relative!r}."
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
    except OSError as exc:
        raise SkillsError(
            f"cannot write {destination}: {exc.strerror or exc}"
        ) from exc
    return STATUS_UPDATED if existing is not None else STATUS_INSTALLED
