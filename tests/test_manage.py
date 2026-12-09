
from __future__ import annotations

import pytest

from queria.cli import main


def test_create_makes_a_private_dataset_by_default(queria_api, capfd) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    (call,) = [c for c in queria_api.calls if c[0] == "/api/datasets"]
    assert call[1] == {"name": "new_one", "visibility": "private"}
    assert "private" in capfd.readouterr().out


def test_create_names_the_clone_that_fills_the_dataset(queria_api, capfd) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    out = capfd.readouterr().out
    assert "fdl clone https://data.queria.invalid/datasets/alice/new_one/" in out


def test_create_names_the_remote_on_the_storage_asked_for(queria_api, capfd) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--storage-url", "https://data.example.invalid", "dataset", "create", "new_one"])
    assert exit_info.value.code == 0

    out = capfd.readouterr().out
    assert "fdl clone https://data.example.invalid/datasets/alice/new_one/" in out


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
