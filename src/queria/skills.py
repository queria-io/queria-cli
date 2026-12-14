"""Installs the agent skills that ship with queria into the directories agents read."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from queria import core

if TYPE_CHECKING:
    from importlib.resources.abc import Traversable

BUNDLED = "bundled_skills"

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


def from_files(files: dict[str, bytes]) -> dict[str, Skill]:
    """Skills from ``<skill>/<path>`` keys; a directory without a SKILL.md is none."""
    grouped: dict[str, dict[str, bytes]] = {}
    for key, body in files.items():
        name, _, inner = key.partition("/")
        grouped.setdefault(name, {})[inner] = body
    return {
        name: Skill(name, _description(grouped[name]["SKILL.md"]), grouped[name])
        for name in sorted(grouped)
        if "SKILL.md" in grouped[name]
    }


def _bundled_files() -> dict[str, bytes]:
    root = resources.files("queria") / BUNDLED

    def walk(node: Traversable, prefix: str) -> dict[str, bytes]:
        return {
            key: body
            for child in node.iterdir()
            if not child.name.startswith(("_", "."))
            for key, body in (
                walk(child, f"{prefix}{child.name}/").items()
                if child.is_dir()
                else [(f"{prefix}{child.name}", child.read_bytes())]
            )
        }

    return walk(root, "")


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


def load() -> dict[str, Skill]:
    """Every skill that ships with this version of queria."""
    return from_files(_bundled_files())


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
                    f"{skill.name} holds a file that would be written "
                    f"outside {destination}: {relative!r}."
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
    except OSError as exc:
        raise SkillsError(
            f"cannot write {destination}: {exc.strerror or exc}"
        ) from exc
    return STATUS_UPDATED if existing is not None else STATUS_INSTALLED
