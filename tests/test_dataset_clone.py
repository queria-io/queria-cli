import argparse

from queria import api, cli, core, dataset_clone


def args(**kw) -> argparse.Namespace:
    return argparse.Namespace(**{"storage": None, "working": None, "branch": None, **kw})


def test_it_clones_the_dataset_url() -> None:
    got = dataset_clone.clone_args(args(), api.Dataset(handle="alice", name="towns"))
    assert got == ["clone", f"{core.DEFAULT_STORAGE}/datasets/alice/towns/"]


def test_it_passes_the_working_metadata_and_the_branch() -> None:
    got = dataset_clone.clone_args(
        args(storage="https://data.example.invalid", working="w.sqlite", branch="fix"),
        api.Dataset(handle="alice", name="towns"),
    )
    assert got == ["clone", "https://data.example.invalid/datasets/alice/towns/", "w.sqlite", "--branch", "fix"]


def test_it_leaves_the_branch_to_fdl_when_none_is_given() -> None:
    parsed = cli.build_parser().parse_args(["dataset", "clone", "alice/towns"])
    got = dataset_clone.clone_args(parsed, api.Dataset(handle="alice", name="towns"))
    assert "--branch" not in got


def test_it_clones_from_where_queria_io_serves_the_dataset() -> None:
    dataset = api.Dataset(
        handle="alice", name="towns", public_url="https://data-stg.example.invalid/datasets/alice/towns"
    )
    got = dataset_clone.clone_args(args(), dataset)
    assert got == ["clone", "https://data-stg.example.invalid/datasets/alice/towns/"]
