import json
from pathlib import Path

import pytest

from queria import cli


def fake_fdl(directory: Path, version: str, code: int = 0) -> Path:
    """An fdl that prints its version, or writes down how it was run."""
    path = directory / "fdl"
    path.write_text(
        f"""#!/usr/bin/env python3
import json, os, sys
if sys.argv[1:] == ["--version"]:
    print("{version}")
    sys.exit(0 if "{version}" else 2)
aws = {{k: v for k, v in os.environ.items() if k.startswith("AWS_")}}
open("{directory}/ran.json", "w").write(json.dumps([sys.argv[1:], aws]))
sys.exit({code})
"""
    )
    path.chmod(0o755)
    return path


def run(*args: str) -> int:
    with pytest.raises(SystemExit) as exited:
        cli.main(["--storage-url", "https://data.example.invalid/", "fdl", *args])
    return exited.value.code


@pytest.mark.parametrize("version", ["fdl 0.51.0", "fdl 0.51.0-rc.1", "fdl 1.0.0", "fdl 2.0.0-rc.1"])
def test_it_runs_fdl_with_the_token(tmp_path, monkeypatch, version) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "qk_alice")
    monkeypatch.setenv("QUERIA_FDL", str(fake_fdl(tmp_path, version, code=3)))
    assert run("push", "--to", "default") == 3
    args, aws = json.loads((tmp_path / "ran.json").read_text())
    assert args == ["push", "--to", "default"]
    assert aws["AWS_ENDPOINT_URL"] == "https://data.example.invalid"
    assert aws["AWS_SESSION_TOKEN"] == "qk_alice"


def test_it_passes_options_that_come_first(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "qk_alice")
    monkeypatch.setenv("QUERIA_FDL", str(fake_fdl(tmp_path, "fdl 0.51.0")))
    assert run("-C", "site", "push") == 0
    assert json.loads((tmp_path / "ran.json").read_text())[0] == ["-C", "site", "push"]


@pytest.mark.parametrize("version", ["", "fdl 0.50.2"])
def test_it_refuses_an_older_fdl(tmp_path, monkeypatch, capsys, version) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "qk_alice")
    monkeypatch.setenv("QUERIA_FDL", str(fake_fdl(tmp_path, version)))
    assert run("push") == 1
    assert "FDL 0.51 or later was not found" in capsys.readouterr().err
    assert not (tmp_path / "ran.json").exists()


def test_it_needs_a_token(capsys) -> None:
    assert run("push") == 1
    assert "queria login" in capsys.readouterr().err
