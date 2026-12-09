"""`queria report share|transfer` and `queria dataset share|transfer`."""

from __future__ import annotations

import argparse
import sys
from typing import Any
from urllib.parse import quote, urlencode

from queria import api, manage, reports

PERMISSIONS = ("read", "write")
DATASET_PERMISSIONS = (*PERMISSIONS, "admin")
LIST_COLUMNS = ("kind", "name", "permission")

ADMIN_SCOPE_HINT = (
    "Transferring needs a token with the accounts:admin permission. Get a "
    "short-lived one with `queria auth refresh --scopes accounts:admin`, then "
    "run this again."
)


def _client(args: argparse.Namespace) -> api.Client:
    return reports._client(args)


def _base(args: argparse.Namespace, client: api.Client) -> str:
    if args.share_kind == "report":
        handle, slug = reports.parse_ref(args.target)
        return f"/api/reports/{handle}/{slug}"
    try:
        dataset = manage._resolve(client, args.target)
    except manage.CommandError as exc:
        raise api.ApiError(str(exc)) from exc
    return f"/api/datasets/{dataset.handle}/{dataset.name}"


def _principal(args: argparse.Namespace) -> dict[str, str]:
    return {"user": args.user} if args.user else {"team": args.team}


def _user_name(user: dict[str, Any]) -> Any:
    return user.get("handle") or user.get("id")


def _rows(grants: list[dict[str, Any]]) -> list[tuple]:
    return [
        ("team", g["team"]["name"], g.get("permission"))
        if g.get("team")
        else ("user", _user_name(g.get("user") or {}), g.get("permission"))
        for g in grants
    ]


def run_list(args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    client = _client(args)
    result = client.request("GET", f"{_base(args, client)}/grants")
    access = result.get("member_access") or result.get("visibility")
    print(f"Access: {access}", file=sys.stderr)
    _emit_rows(LIST_COLUMNS, _rows(result.get("grants", [])), args.format, args.out)
    return 0


def run_add(args: argparse.Namespace) -> int:
    client = _client(args)
    body = {**_principal(args), "permission": args.permission}
    client.request("PUT", f"{_base(args, client)}/grants", body)
    who = args.user or f"team {args.team}"
    print(f"Shared {args.target} with {who} ({args.permission}).")
    return 0


def run_remove(args: argparse.Namespace) -> int:
    client = _client(args)
    query = urlencode(_principal(args), quote_via=quote)
    client.request("DELETE", f"{_base(args, client)}/grants?{query}")
    who = args.user or f"team {args.team}"
    print(f"Stopped sharing {args.target} with {who}.")
    return 0


def run_restrict(args: argparse.Namespace) -> int:
    """Only for datasets: who among the members can read and write it."""
    client = _client(args)
    access = "members" if args.members else "restricted"
    client.request("PUT", f"{_base(args, client)}/member-access", {"member_access": access})
    who = "every member" if args.members else "admins and the people it is shared with"
    print(f"{args.target} can now be read by {who}.")
    return 0


def run_transfer(args: argparse.Namespace) -> int:
    client = _client(args)
    base = _base(args, client)
    owner = api.validate_handle(args.owner)
    warning = (
        "Members of the new owner can read and write it, and its sharing is removed."
        if args.share_kind == "dataset"
        else "It cannot be moved back, and a public report's /reports/<handle>/<slug> URL changes."
    )
    if not manage._confirm(f"Transfer {args.target} to {owner}? {warning}", args.yes):
        print("Nothing was transferred.", file=sys.stderr)
        return 1
    try:
        result = client.request("POST", f"{base}/transfer", {"owner": owner})
    except api.ApiError as exc:
        if exc.code == "insufficient_scope":
            raise api.ApiError(ADMIN_SCOPE_HINT) from exc
        raise
    name = result.get("full_name") or f"{owner} ({result.get('path') or result.get('id')})"
    print(f"Transferred to {name}.")
    return 0


_HANDLERS = {
    "list": run_list,
    "add": run_add,
    "remove": run_remove,
    "restrict": run_restrict,
    "transfer": run_transfer,
}


def run(args: argparse.Namespace) -> int:
    try:
        return _HANDLERS[args.share_command](args)
    except api.ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _add_principal(parser: argparse.ArgumentParser, kind: str) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    who = "a member" if kind == "report" else "a Queria user"
    group.add_argument("--user", metavar="HANDLE", help=f"{who}, by their handle (or user id if they have no handle)")
    group.add_argument("--team", metavar="NAME", help="a team of the owning organization")


def add_parsers(sub: Any, kind: str) -> None:
    """`share` and `transfer` under `queria report` or `queria dataset`."""
    from queria.cli import _add_output_args

    metavar = "handle/slug" if kind == "report" else "name|handle/name"
    what = "private report" if kind == "report" else "dataset"
    p_share = sub.add_parser(
        "share",
        help=f"list, add or remove who a {what} is shared with",
        description=(
            "Share a private report of an organization with one of its members or "
            "teams. Only private reports can be shared; the creator and the "
            "organization's admins manage it."
            if kind == "report"
            else "Share a dataset with any Queria user by handle, or with a team of "
            "the owning organization. The owner's admins and people shared with "
            "admin manage it. Sharing with a member of the organization takes "
            "effect once the dataset is restricted (`share restrict`)."
        ),
    )
    share_sub = p_share.add_subparsers(dest="share_command", required=True)

    p_list = share_sub.add_parser("list", help="list who it is shared with")
    p_list.add_argument("target", metavar=metavar)
    _add_output_args(p_list)

    p_add = share_sub.add_parser("add", help="share it, or change an existing share")
    p_add.add_argument("target", metavar=metavar)
    _add_principal(p_add, kind)
    p_add.add_argument(
        "--permission",
        choices=PERMISSIONS if kind == "report" else DATASET_PERMISSIONS,
        default="read",
    )

    p_remove = share_sub.add_parser("remove", help="stop sharing it")
    p_remove.add_argument("target", metavar=metavar)
    _add_principal(p_remove, kind)

    if kind == "dataset":
        p_restrict = share_sub.add_parser(
            "restrict",
            help="limit it to admins and the people it is shared with, or open it to every member",
        )
        p_restrict.add_argument("target", metavar=metavar)
        p_restrict.add_argument(
            "--members", action="store_true", help="every member can read and write it again"
        )

    p_transfer = sub.add_parser(
        "transfer",
        help=f"move a {kind} to another account",
        description=(
            "Needs a token with accounts:admin "
            "(`queria auth refresh --scopes accounts:admin`). "
            + (
                "Moves a report you created from your personal account to an "
                "organization you belong to."
                if kind == "report"
                else "You must be an admin of both accounts. The old name keeps "
                "working until the old owner makes a dataset with the same name."
            )
        ),
    )
    p_transfer.add_argument("target", metavar=metavar)
    p_transfer.add_argument("owner", help="the handle of the new owner")
    p_transfer.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
    for parser in (p_list, p_add, p_remove, p_transfer, *([p_restrict] if kind == "dataset" else [])):
        parser.set_defaults(share_kind=kind)
    p_transfer.set_defaults(share_command="transfer")
