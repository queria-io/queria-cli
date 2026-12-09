
from __future__ import annotations

from pathlib import Path

from queria.auth import tomllib

REPO = Path(__file__).resolve().parent.parent

INSERTION_FLAG = "<!-- version list -->"


def test_the_changelog_says_where_the_next_release_goes() -> None:
    changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    assert INSERTION_FLAG in changelog, (
        "CHANGELOG.md has no insertion flag, so releases will stop adding to it "
        "without failing. Put back the "
        f"{INSERTION_FLAG!r} line under the heading."
    )


def test_the_changelog_is_left_in_the_mode_that_needs_the_flag() -> None:
    config = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    changelog = config["tool"]["semantic_release"].get("changelog", {})
    assert changelog.get("mode", "update") == "update"
