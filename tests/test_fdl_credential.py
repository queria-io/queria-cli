import subprocess
import sys

import tomllib

import pytest

from queria import auth, fdl_credential
from queria.cli import main

STORAGE = "https://data.queria.io"
GET = "protocol=https\nhost=data.queria.io\npath=datasets/queria/towns/\n\n"


def test_answers_the_storage_host_with_the_token() -> None:
    assert fdl_credential.answer(GET, "qd_x", STORAGE) == (
        "protocol=https\nhost=data.queria.io\nusername=queria\npassword=qd_x\n"
    )


def test_answers_nothing_for_another_host_or_without_a_token() -> None:
    assert fdl_credential.answer(GET.replace("data.queria.io", "github.com"), "qd_x", STORAGE) == ""
    assert fdl_credential.answer(GET, None, STORAGE) == ""


def test_register_adds_once_and_keeps_the_rest(tmp_path) -> None:
    config = tmp_path / "fdl" / "config.toml"
    config.parent.mkdir()
    config.write_text('[credential."https://other.example.org"]\nhelper = "other get-token"\n')

    assert fdl_credential.register(STORAGE + "/", config) == "added"
    assert fdl_credential.register(STORAGE, config) == "unchanged"
    text = config.read_text()
    assert 'helper = "other get-token"' in text
    assert text.count("queria auth fdl-credential") == 1


def test_register_leaves_a_helper_the_user_set(tmp_path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[credential."https://data.queria.io"]\nhelper = "mine"\n')
    assert fdl_credential.register(STORAGE, config) == "kept"
    assert 'helper = "mine"' in config.read_text()


def test_register_names_a_storage_other_than_the_default(tmp_path) -> None:
    config = tmp_path / "config.toml"
    assert fdl_credential.register("http://localhost:8787", config) == "added"
    assert "queria --storage-url http://localhost:8787 auth fdl-credential" in config.read_text()
    assert fdl_credential.register("http://localhost:8787/", config) == "unchanged"


def test_the_command_answers_get(monkeypatch) -> None:
    monkeypatch.setenv("QUERIA_TOKEN", "qd_from_env")
    answered = subprocess.run(
        [sys.executable, "-m", "queria.cli", "auth", "fdl-credential", "get"],
        input=GET,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "password=qd_from_env" in answered.stdout


@pytest.mark.parametrize("logout", [["logout"], ["auth", "clear"]])
def test_register_and_logout_preserve_other_credentials(logout, capsys):
    path = fdl_credential.credentials_path()
    path.parent.mkdir()
    original = '["https://example.org/"]\ncredential_process = ["other"]\n'
    path.write_text(original)
    path.chmod(0o600)
    auth.set_token("qk_testtoken123")
    main(["auth", "fdl-credential", "register"])
    main(["auth", "fdl-credential", "register"])
    assert "qk_testtoken123" not in capsys.readouterr().out
    assert tomllib.loads(path.read_text()) == {
        **tomllib.loads(original),
        "https://data.queria.io/datasets/": {
            "credential_process": ["queria", "auth", "fdl-credential", "token"]
        },
    }
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600
    main(logout)
    assert path.read_text() == original


@pytest.mark.parametrize("prefix", [STORAGE, STORAGE + ":443/", STORAGE + "/datasets/"])
def test_existing_credentials_are_not_changed(prefix):
    path = fdl_credential.credentials_path()
    path.parent.mkdir()
    original = f'["{prefix}"]\ncredential_process = ["mine"]\n'
    path.write_text(original)
    path.chmod(0o600)
    assert fdl_credential.configure_process() == "kept"
    assert fdl_credential.configure_process(remove=True) == "unchanged"
    assert path.read_text() == original


def test_bad_config_stays_private(capsys):
    path = fdl_credential.credentials_path()
    path.parent.mkdir()
    path.write_text("malformed_private_content")
    path.chmod(0o600)
    auth.set_token("qk_testtoken123")
    with pytest.raises(SystemExit):
        main(["auth", "fdl-credential", "register"])
    assert "malformed_private_content" not in capsys.readouterr().err
    assert path.read_text() == "malformed_private_content"


def test_token_responds_only_on_pipe(monkeypatch):
    cmd = [sys.executable, "-m", "queria.cli", "auth", "fdl-credential", "token"]
    missing = subprocess.run(cmd, input="", capture_output=True, text=True)
    assert missing.returncode and not missing.stdout
    monkeypatch.setenv("QUERIA_TOKEN", "qd_from_env")
    answered = subprocess.run(cmd, input="", capture_output=True, text=True, check=True)
    assert answered.stdout == "qd_from_env"
    assert "qd_from_env" not in answered.stderr
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    with pytest.raises(SystemExit):
        main(cmd[3:])
