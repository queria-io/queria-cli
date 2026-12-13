
from __future__ import annotations

import functools
import io
import json
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from queria import skills
from queria.cli import main

QUERIA_SKILL = b"""---
name: queria
description: Explore and query Queria's public Japanese open data.
---

# Queria Open Data Exploration

Run `uvx queria list` to see what is published.
"""

PUBLISH_SKILL = b"""---
name: queria-publish-dataset
description: Publish a dataset of your own to Queria.
---

# Publishing

Run `uvx queria create <name>`.
"""

FILES = {
    "skills/queria/SKILL.md": QUERIA_SKILL,
    "skills/queria/references/sql-recipes.md": b"# Recipes\n",
    "skills/queria-publish-dataset/SKILL.md": PUBLISH_SKILL,
    "skills/notes/README.md": b"# Notes\n",
    "README.md": b"# Queria Skills\n",
}

PREFIX = "skills-main"


def build_archive(
    files: dict[str, bytes] | None = None,
    *,
    extra: list[tarfile.TarInfo] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, body in (FILES if files is None else files).items():
            info = tarfile.TarInfo(f"{PREFIX}/{name}")
            info.size = len(body)
            info.mtime = 0
            archive.addfile(info, io.BytesIO(body))
        for info in extra or []:
            archive.addfile(info)
    return buffer.getvalue()


class _ArchiveStub(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.server.requests.append(self.path)
        data = self.server.archive
        if data is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture
def skills_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _ArchiveStub)
    server.requests = []
    server.archive = build_archive()
    thread = threading.Thread(
        target=functools.partial(server.serve_forever, poll_interval=0.01),
        daemon=True,
    )
    thread.start()
    monkeypatch.setenv(
        skills.ENV_SOURCE_URL,
        f"http://127.0.0.1:{server.server_address[1]}/skills.tar.gz",
    )
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def workspace(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / ".git").mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)
    return project


def _rows(capsys: pytest.CaptureFixture) -> list[dict]:
    return json.loads(capsys.readouterr().out)


def test_list_names_every_skill_with_its_description(
    skills_source, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "list", "--format", "json"])
    rows = _rows(capsys)
    assert [r["name"] for r in rows] == ["queria", "queria-publish-dataset"]
    assert rows[0]["description"].startswith("Explore and query Queria's")


def test_a_directory_without_a_skill_md_is_not_a_skill(skills_source) -> None:
    published, _ = skills.load()
    assert "notes" not in published


def test_show_prints_the_skill_md(
    skills_source, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "show", "queria"])
    assert "# Queria Open Data Exploration" in capsys.readouterr().out


def test_show_suggests_a_close_name(skills_source) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "show", "querai"])
    message = str(exit_info.value)
    assert "queria" in message
    assert "queria skills list" in message


def test_install_writes_the_shared_directory_by_default(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "--format", "json"])

    rows = _rows(capsys)
    assert {r["status"] for r in rows} == {"installed"}
    assert (workspace / ".agents/skills/queria/SKILL.md").read_bytes() == QUERIA_SKILL
    assert (workspace / ".agents/skills/queria/references/sql-recipes.md").exists()
    assert (workspace / ".agents/skills/queria-publish-dataset/SKILL.md").exists()
    assert not (workspace / ".claude").exists()


def test_install_adds_claude_code_when_the_project_is_set_up_for_it(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    (workspace / ".claude").mkdir()

    main(["skills", "install", "queria", "--format", "json"])

    rows = _rows(capsys)
    assert [r["agent"] for r in rows] == ["agents", "claude-code"]
    assert (workspace / ".claude/skills/queria/SKILL.md").read_bytes() == QUERIA_SKILL


def test_install_adds_claude_code_when_the_machine_is_set_up_for_it(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    (Path.home() / ".claude").mkdir()

    main(["skills", "install", "queria", "--format", "json"])

    assert (workspace / ".claude/skills/queria/SKILL.md").exists()


def test_install_takes_one_named_skill(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria", "--format", "json"])

    assert [r["skill"] for r in _rows(capsys)] == ["queria"]
    assert not (workspace / ".agents/skills/queria-publish-dataset").exists()


def test_install_rejects_an_unknown_skill_before_writing_anything(
    skills_source, workspace: Path
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "queria", "nothing-like-this"])
    assert "nothing-like-this" in str(exit_info.value)
    assert not (workspace / ".agents").exists()


def test_global_installs_into_the_home_directory(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria", "--global", "--format", "json"])

    assert (Path.home() / ".agents/skills/queria/SKILL.md").exists()
    assert not (workspace / ".agents").exists()


def test_agents_sharing_a_directory_are_written_once(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(
        [
            "skills", "install", "queria",
            "-a", "codex", "-a", "cursor",
            "--format", "json",
        ]
    )

    rows = _rows(capsys)
    assert len(rows) == 1
    assert rows[0]["agent"] == "codex, cursor"


def test_an_agent_with_its_own_directory_gets_it(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria", "-a", "opencode", "-g", "--format", "json"])

    assert (Path.home() / ".config/opencode/skills/queria/SKILL.md").exists()


def test_dir_overrides_the_table(
    skills_source, workspace: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    elsewhere = tmp_path / "elsewhere"
    main(["skills", "install", "queria", "--dir", str(elsewhere), "--format", "json"])

    assert (elsewhere / "queria/SKILL.md").exists()


def test_dir_and_agent_together_are_refused(skills_source, workspace: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "--dir", "somewhere", "-a", "codex"])
    assert "--dir" in str(exit_info.value)


def test_install_goes_to_the_repository_root_not_the_subdirectory(
    skills_source, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = workspace / "packages" / "web"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    main(["skills", "install", "queria"])

    assert (workspace / ".agents/skills/queria/SKILL.md").exists()
    assert not (nested / ".agents").exists()


def test_installing_twice_changes_nothing(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria"])
    installed = workspace / ".agents/skills/queria/SKILL.md"
    before = installed.stat().st_mtime_ns
    capsys.readouterr()

    time.sleep(0.01)
    main(["skills", "install", "queria", "--format", "json"])

    assert [r["status"] for r in _rows(capsys)] == ["unchanged"]
    assert installed.stat().st_mtime_ns == before


def test_an_edited_skill_is_not_overwritten(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria"])
    installed = workspace / ".agents/skills/queria/SKILL.md"
    edit = "\nOur team always filters by 東京都.\n".encode()
    installed.write_bytes(QUERIA_SKILL + edit)
    capsys.readouterr()

    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "queria", "--format", "json"])

    assert "--force" in str(exit_info.value)
    assert [r["status"] for r in _rows(capsys)] == ["blocked"]
    assert edit in installed.read_bytes()


def test_force_replaces_an_edited_skill_and_its_leftovers(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria"])
    directory = workspace / ".agents/skills/queria"
    (directory / "SKILL.md").write_bytes(b"edited\n")
    (directory / "references" / "stale.md").write_bytes(b"from an older release\n")
    capsys.readouterr()

    main(["skills", "install", "queria", "--force", "--format", "json"])

    assert [r["status"] for r in _rows(capsys)] == ["updated"]
    assert (directory / "SKILL.md").read_bytes() == QUERIA_SKILL
    assert not (directory / "references" / "stale.md").exists()


def test_an_empty_directory_is_written_into(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    (workspace / ".agents/skills/queria").mkdir(parents=True)

    main(["skills", "install", "queria", "--format", "json"])

    assert [r["status"] for r in _rows(capsys)] == ["installed"]
    assert (workspace / ".agents/skills/queria/SKILL.md").read_bytes() == QUERIA_SKILL


def test_force_gets_past_a_file_it_cannot_read(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria"])
    directory = workspace / ".agents/skills/queria"
    (directory / "SKILL.md").write_bytes(b"edited\n")
    (directory / "dangling.md").symlink_to(workspace / "gone.md")
    capsys.readouterr()

    main(["skills", "install", "queria", "--force", "--format", "json"])

    assert [r["status"] for r in _rows(capsys)] == ["updated"]
    assert (directory / "SKILL.md").read_bytes() == QUERIA_SKILL
    assert not (directory / "dangling.md").exists()


def test_a_file_that_cannot_be_read_is_not_mistaken_for_the_published_copy(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "install", "queria"])
    directory = workspace / ".agents/skills/queria"
    (directory / "dangling.md").symlink_to(workspace / "gone.md")
    capsys.readouterr()

    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "queria", "--format", "json"])

    assert "--force" in str(exit_info.value)
    assert [r["status"] for r in _rows(capsys)] == ["blocked"]


@pytest.mark.parametrize("force", [[], ["--force"]])
def test_a_symlinked_directory_is_left_to_the_tool_that_made_it(
    skills_source,
    workspace: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
    force: list[str],
) -> None:
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    (canonical / "SKILL.md").write_bytes(b"managed elsewhere\n")
    directory = workspace / ".agents/skills"
    directory.mkdir(parents=True)
    (directory / "queria").symlink_to(canonical, target_is_directory=True)

    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "queria", *force, "--format", "json"])

    assert "npx skills" in str(exit_info.value)
    assert [r["status"] for r in _rows(capsys)] == ["symlink"]
    assert (canonical / "SKILL.md").read_bytes() == b"managed elsewhere\n"


@pytest.mark.parametrize("force", [[], ["--force"]])
def test_something_that_is_not_a_skill_is_never_removed(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture, force: list[str]
) -> None:
    directory = workspace / ".agents/skills"
    (directory / "queria" / "src").mkdir(parents=True)
    (directory / "queria" / "src" / "main.py").write_bytes(b"ours\n")

    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install", "queria", *force, "--format", "json"])

    assert "SKILL.md" in str(exit_info.value)
    assert [r["status"] for r in _rows(capsys)] == ["occupied"]
    assert (directory / "queria" / "src" / "main.py").read_bytes() == b"ours\n"


def test_a_plain_file_where_the_directory_belongs_is_not_removed_either(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    directory = workspace / ".agents/skills"
    directory.mkdir(parents=True)
    (directory / "queria").write_bytes(b"not a directory\n")

    with pytest.raises(SystemExit):
        main(["skills", "install", "queria", "--force", "--format", "json"])

    assert [r["status"] for r in _rows(capsys)] == ["occupied"]
    assert (directory / "queria").read_bytes() == b"not a directory\n"


@pytest.mark.parametrize(
    "name",
    [
        f"{PREFIX}/skills/../../escaped/SKILL.md",
        "/etc/skills/evil/SKILL.md",
        f"{PREFIX}/skills/../evil/SKILL.md",
        f"{PREFIX}/skills/queria/C:/Users/you/.claude/skills/x/SKILL.md",
        f"{PREFIX}/skills/C:/evil/SKILL.md",
    ],
)
def test_a_path_that_climbs_out_is_not_a_file_to_install(name: str) -> None:
    assert skills._member_path(name) is None


def test_a_symlink_member_is_not_recreated(skills_source, workspace: Path) -> None:
    link = tarfile.TarInfo(f"{PREFIX}/skills/queria/passwd")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/passwd"
    skills_source.archive = build_archive(extra=[link])

    main(["skills", "install", "queria"])

    assert not (workspace / ".agents/skills/queria/passwd").exists()


def test_an_oversized_file_stops_the_install(
    skills_source, workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(skills, "_MAX_FILE_BYTES", 16)
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "install"])
    assert "larger than" in str(exit_info.value)
    assert not (workspace / ".agents").exists()


def test_an_archive_with_no_skills_says_so(skills_source, workspace: Path) -> None:
    skills_source.archive = build_archive({"README.md": b"# nothing here\n"})
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "list"])
    assert "no skills" in str(exit_info.value)


def _take_the_source_down(server) -> None:
    server.shutdown()
    server.server_close()


def test_the_cache_answers_when_github_is_unreachable(
    skills_source, workspace: Path, capsys: pytest.CaptureFixture
) -> None:
    main(["skills", "list"])
    capsys.readouterr()

    _take_the_source_down(skills_source)
    main(["skills", "install", "queria"])

    assert (workspace / ".agents/skills/queria/SKILL.md").read_bytes() == QUERIA_SKILL
    assert "cached" in capsys.readouterr().err


def test_nothing_cached_and_nothing_reachable_fails(skills_source) -> None:
    _take_the_source_down(skills_source)
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "list"])
    assert "could not reach" in str(exit_info.value)


def test_an_archive_that_is_gone_is_not_answered_from_the_cache(
    skills_source, workspace: Path
) -> None:
    main(["skills", "list"])

    skills_source.archive = None
    with pytest.raises(SystemExit) as exit_info:
        main(["skills", "list"])
    assert "404" in str(exit_info.value)


@pytest.mark.network
def test_the_published_skills_still_install() -> None:
    published, _ = skills.load()
    assert "queria" in published
    assert published["queria"].description
    assert b"uvx queria" in published["queria"].files["SKILL.md"]


def test_the_pinned_release_is_verified_by_its_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(skills.ENV_SOURCE_URL, raising=False)
    published = skills.read_archive(build_archive())
    monkeypatch.setattr(skills, "SKILLS_SHA256", skills.digest(published))
    assert skills.verify(published) == published
    first = next(iter(published.values()))
    edited = skills.Skill(
        first.name, first.description, {**first.files, "SKILL.md": b"changed"}
    )
    changed = {**published, first.name: edited}
    with pytest.raises(skills.SkillsError, match="do not match"):
        skills.verify(changed)


def test_a_source_set_in_the_environment_is_not_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(skills.ENV_SOURCE_URL, "http://127.0.0.1/skills.tar.gz")
    published = skills.read_archive(build_archive())
    assert skills.verify(published) == published
