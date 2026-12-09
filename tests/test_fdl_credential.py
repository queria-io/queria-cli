import subprocess
import sys

from queria import fdl_credential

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
