"""`queria fdl`: run FDL v2 with what it needs to write to data.queria.io.

FDL v2 writes to S3-compatible stores and reads its credentials from `AWS_*`
variables. data.queria.io accepts the same requests, with the Queria token as the
session token. Only the process this starts gets the token.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from typing import Any

from queria import auth, core

# The first release in Rust. The previews of it are numbered 2.0.0.
FIRST = (0, 51)

MISSING = (
    "FDL 0.51 or later was not found: `{fdl}` is {found}. Install it from "
    "https://github.com/queria-io/fdl/releases and set QUERIA_FDL to its path"
)


def store_env(token: str, storage: str) -> dict[str, str]:
    """What FDL v2 needs to write to `s3://datasets/<handle>/<name>/` there."""
    return {
        "AWS_ENDPOINT_URL": storage.rstrip("/"),
        "AWS_REGION": "auto",
        # FDL signs with these, but only the token is checked.
        "AWS_ACCESS_KEY_ID": "queria",
        "AWS_SECRET_ACCESS_KEY": "queria",
        "AWS_SESSION_TOKEN": token,
    }


def find(environ: Mapping[str, str]) -> str:
    """The FDL v2 command. The older FDL that queria installs has the same name."""
    fdl = environ.get("QUERIA_FDL") or "fdl"
    path = shutil.which(fdl, path=environ.get("PATH"))
    if path is None:
        raise FileNotFoundError(MISSING.format(fdl=fdl, found="not installed"))
    shown = subprocess.run([path, "--version"], capture_output=True, text=True)
    version = shown.stdout.strip()
    number = re.match(r"fdl (\d+)\.(\d+)\.", version)
    if shown.returncode != 0 or not number or (int(number[1]), int(number[2])) < FIRST:
        raise FileNotFoundError(MISSING.format(fdl=path, found=version or "an older FDL"))
    return path


def run(args: argparse.Namespace) -> int:
    token, _ = auth.resolve_token(args.token)
    if token is None:
        print("error: log in first: queria login", file=sys.stderr)
        return 1
    try:
        fdl = find(os.environ)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    env = {**os.environ, **store_env(token, args.storage or core.DEFAULT_STORAGE)}
    return subprocess.run([fdl, *args.fdl_args], env=env).returncode


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "fdl",
        # Options belong to fdl, also ones that come first.
        prefix_chars="\0",
        add_help=False,
        help="run FDL v2 with your Queria token, to push and publish a dataset",
        description=(
            "Runs `fdl` (0.51 or later) with your Queria token. In datapackage.json, set "
            "\"fdl:publish\" to {\"default\": {\"store\": \"s3://datasets/<handle>/<name>/\", "
            "\"url\": \"https://data.queria.io/datasets/<handle>/<name>/\"}}."
        ),
    )
    p.add_argument(
        "fdl_args", nargs=argparse.REMAINDER, metavar="...", help="passed to fdl, such as push"
    )
