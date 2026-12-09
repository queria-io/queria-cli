"""`queria dataset clone`: `fdl clone` for a dataset on Queria, by its handle/name."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from queria import api, manage


def clone_args(args: argparse.Namespace, dataset: api.Dataset) -> list[str]:
    """The arguments of the `fdl clone` it runs."""
    remote = manage.remote_url(args, dataset) + "/"
    working = [args.working] if args.working else []
    branch = ["--branch", args.branch] if args.branch else []
    return ["clone", remote, *working, *branch]


def run(args: argparse.Namespace) -> int:
    from fdl.cli import app

    value = args.dataset
    try:
        dataset = (
            api.Dataset(*api.parse_slug(value))
            if "/" in value
            else manage._resolve(manage._client(args), value)
        )
    except (manage.CommandError, api.ApiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        app(args=clone_args(args, dataset), prog_name="fdl")
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


def add_parser(dataset_sub: Any) -> None:
    p = dataset_sub.add_parser(
        "clone",
        help="make a working copy of a dataset to change and push (runs fdl clone)",
        description=(
            "Runs `fdl clone` on the dataset's URL. Write to the working metadata "
            "with DuckDB, then `fdl commit` and `fdl push` it."
        ),
    )
    p.add_argument("dataset", metavar="name|handle/name", help="the dataset")
    p.add_argument(
        "working", nargs="?", help="the working metadata (default: <name>.sqlite here)"
    )
    p.add_argument(
        "--branch", "-b", help="the branch to build on (default: the dataset's default branch)"
    )
