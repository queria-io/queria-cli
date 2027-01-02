
from __future__ import annotations

import pytest

from queria import core
from queria.cli import main


def test_create_makes_a_private_dataset_by_default(queria_api, capfd) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    (call,) = [c for c in queria_api.calls if c[0] == "/api/datasets"]
    assert call[1] == {"name": "new_one", "visibility": "private"}
    assert "private" in capfd.readouterr().out


def test_create_shows_publish_steps_for_the_new_dataset(queria_api, capfd, monkeypatch) -> None:
    monkeypatch.setattr(core, "DEFAULT_STORAGE", "https://data.queria.invalid")
    monkeypatch.delenv("FDL_REGISTRY", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    out = capfd.readouterr().out
    assert "fdl init" in out
    assert "fdl host add --gateway alice/new_one" in out
    assert 'fdl publish -m "Initial publication"' in out
    assert "fdl clone" not in out
    assert ".fdl/work.sqlite" not in out


def test_create_preserves_remote_when_fdl_uses_another_registry(queria_api, capfd, monkeypatch):
    monkeypatch.setenv("FDL_REGISTRY", "https://example.invalid/another/")
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 0
    assert "fdl host add --gateway https://data.queria.invalid/datasets/alice/new_one/" in capfd.readouterr().out


def test_create_names_the_remote_on_the_storage_asked_for(queria_api, capfd, monkeypatch) -> None:
    monkeypatch.delenv("FDL_REGISTRY", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        main(["--storage-url", "https://data.example.invalid", "dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    out = capfd.readouterr().out
    assert "fdl host add --gateway https://data.example.invalid/datasets/alice/new_one/" in out


def test_an_account_without_a_handle_is_sent_to_the_browser(
    queria_api, capfd
) -> None:
    queria_api.handle_required = True

    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 1

    err = capfd.readouterr().err
    assert "handle" in err and "browser" in err


def test_deleting_keeps_going_until_the_objects_are_gone(
    queria_api, capfd
) -> None:
    queria_api.purge_rounds_left = 3

    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "delete", "sales", "--yes"])
    assert exit_info.value.code == 0

    deletes = [c for c in queria_api.calls if c[0].startswith("/api/datasets/")]
    assert len(deletes) == 3
    assert "Deleted alice/sales" in capfd.readouterr().out


def test_a_delete_can_be_resumed_by_full_name(queria_api) -> None:
    queria_api.datasets.clear()

    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "delete", "alice/sales", "--yes"])
    assert exit_info.value.code == 0
    assert "/api/datasets/alice/sales" in [c[0] for c in queria_api.calls]


def test_deleting_a_name_you_do_not_have_says_so(queria_api, capfd) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "delete", "nothing_here", "--yes"])
    assert exit_info.value.code == 1
    assert "no dataset named 'nothing_here'" in capfd.readouterr().err
