
from __future__ import annotations

import json
import time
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
    "queria/SKILL.md": QUERIA_SKILL,
    "queria/references/sql-recipes.md": b"# Recipes\n",
    "queria-publish-dataset/SKILL.md": PUBLISH_SKILL,
    "notes/README.md": b"# Notes\n",
    "README.md": b"# Queria Skills\n",
}


@pytest.fixture
def skills_source(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    files = dict(FILES)
    monkeypatch.setattr(skills, "_bundled_files", lambda: files)
    return files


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
    assert "notes" not in skills.load()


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


def test_the_bundled_skills_load() -> None:
    bundled = skills.load()
    assert list(bundled) == ["queria-cli"]
    skill = bundled["queria-cli"]
    assert skill.description.startswith("Explore and query Queria")
    assert b"uvx queria" in skill.files["SKILL.md"]
    assert set(skill.files) >= {"references/sql-recipes.md", "references/feedback.md"}
