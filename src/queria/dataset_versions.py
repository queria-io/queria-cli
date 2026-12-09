"""`queria dataset versions`: a dataset's history."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from queria import api, auth, manage

VERSION_COLUMNS = ("seq", "id", "created_at", "author", "message")


def run_versions(args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    if "/" in args.dataset:
        token, _ = auth.resolve_token(getattr(args, "token", None))
        client = api.Client(token or "", anonymous=True)
    else:
        client = manage._client(args)
    dataset = manage._resolve(client, args.dataset)
    versions = (
        client.request("GET", f"/api/datasets/{dataset.handle}/{dataset.name}/versions").get("versions")
        or []
    )
    rows = [
        (v.get("seq"), v.get("id"), v.get("createdAt"), v.get("author"), v.get("message"))
        for v in versions
    ]
    _emit_rows(VERSION_COLUMNS, rows, args.format, args.out)
    return 0


def run(args: argparse.Namespace) -> int:
    try:
        return run_versions(args)
    except (manage.CommandError, api.ApiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def add_parsers(dataset_sub: Any) -> None:
    from queria.cli import _add_output_args

    p_versions = dataset_sub.add_parser("versions", help="list a dataset's versions, newest first")
    p_versions.add_argument("dataset", metavar="name|handle/name", help="the dataset")
    _add_output_args(p_versions)

