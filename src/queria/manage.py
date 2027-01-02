"""`queria dataset create`, `edit` and `delete`: the dataset itself, on Queria."""

from __future__ import annotations

import argparse
import os
import shlex
import sys

from queria import api, auth, core


class CommandError(RuntimeError):
    """Anything that should end the command with a message and no traceback."""


def _resolve(client: api.Client, value: str) -> api.Dataset:
    if "/" in (value or ""):
        handle, name = api.parse_slug(value)
        return api.Dataset(handle=handle, name=name)
    name = api.validate_name(value)
    try:
        dataset = client.find_dataset(name)
    except api.AmbiguousDatasetError as exc:
        raise CommandError(str(exc)) from exc
    if dataset is None:
        raise CommandError(f"you have no dataset named {name!r}.")
    return dataset


HANDLE_REQUIRED = (
    "This account has no handle yet, and every dataset lives under one "
    "(queria.io/datasets/<handle>/<name>).\n"
    "Handles are taken in the browser and only there: open {url}, sign in and "
    "set yours, then run this again."
)

PURGE_ROUNDS = 100


def _client(args: argparse.Namespace) -> api.Client:
    token, _ = auth.resolve_token(getattr(args, "token", None))
    if not token:
        raise CommandError(
            "no API token. Run `queria login` first (or set QUERIA_TOKEN)."
        )
    return api.Client(token)


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        print(
            f"{question}\nNot a terminal, so nothing was assumed. "
            f"Re-run with --yes to answer yes.",
            file=sys.stderr,
        )
        return False
    try:
        answer = input(f"{question} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print(file=sys.stderr)
        return False
    return answer in ("y", "yes")


def remote_url(args: argparse.Namespace, dataset: api.Dataset) -> str:
    storage = getattr(args, "storage", None)
    if storage and storage != core.DEFAULT_STORAGE:
        return api.public_url(storage, dataset.handle, dataset.name)
    return dataset.public_url or api.public_url(
        core.DEFAULT_STORAGE, dataset.handle, dataset.name
    )


def run_create(args: argparse.Namespace) -> int:
    """Make the container."""
    name = api.validate_name(args.name)
    visibility = "public" if args.public else "private"
    client = _client(args)
    try:
        dataset = client.create_dataset(
            name, visibility=visibility, owner=getattr(args, "owner", None)
        )
    except api.ApiError as exc:
        if exc.code == "handle_required":
            raise CommandError(HANDLE_REQUIRED.format(url=api.base_url())) from exc
        raise
    print(f"Created {dataset.slug} ({dataset.visibility}).")
    remote = remote_url(args, dataset).rstrip("/")
    registry = os.environ.get("FDL_REGISTRY", f"{core.DEFAULT_STORAGE}/datasets")
    target = dataset.slug if remote == f"{registry.rstrip('/')}/{dataset.slug}" else remote + "/"
    print("From your FDL project (after fdl init and adding data), run:")
    print(f"  fdl host add --gateway {shlex.quote(target)}")
    print('  fdl publish -m "Initial publication"')
    return 0


def run_edit(args: argparse.Namespace) -> int:
    archive = getattr(args, "archive", None)
    given = [value for value in (args.visibility, archive) if value is not None]
    if not given:
        raise CommandError("nothing to change: give --public, --private, --archive or --unarchive")
    if len(given) > 1:
        raise CommandError("change one setting per run")
    client = _client(args)
    dataset = _resolve(client, args.name)
    if archive is not None:
        client.request(
            "POST" if archive else "DELETE",
            f"/api/datasets/{dataset.handle}/{dataset.name}/archive",
        )
        state = "is archived" if archive else "is no longer archived"
        print(f"{dataset.slug} {state}.")
    if args.visibility is not None:
        updated = client.update_dataset(
            dataset.handle, dataset.name, visibility=args.visibility
        )
        print(f"{updated.slug} is now {updated.visibility}.")
    return 0


def run_delete(args: argparse.Namespace) -> int:
    client = _client(args)
    dataset = _resolve(client, args.name)
    if not _confirm(f"Delete {dataset.slug} and everything in it?", args.yes):
        print("Nothing was deleted.", file=sys.stderr)
        return 1

    for round_number in range(1, PURGE_ROUNDS + 1):
        if client.delete_dataset(dataset.handle, dataset.name):
            print(f"Deleted {dataset.slug}.")
            return 0
        if round_number == 1:
            print("  deleting objects...", file=sys.stderr)
    raise CommandError(
        f"{dataset.slug} is no longer served, but Queria still has objects of "
        f"it in storage, and they count against your quota until they are "
        f"gone. Carry on with `queria dataset delete {dataset.slug}` (the full name: "
        f"a deleted dataset is not listed any more)."
    )


_HANDLERS = {"create": run_create, "edit": run_edit, "delete": run_delete}


def run(args: argparse.Namespace) -> int:
    try:
        return _HANDLERS[args.dataset_command](args)
    except (CommandError, api.ApiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
