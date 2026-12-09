"""Stars, follows and comments: `queria star`, `queria follow`, `queria report comment`."""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any

from queria import api, manage, reports

STAR_KINDS = ("dataset", "table", "report", "map", "dashboard")

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_REF_HELP = (
    "dataset: <handle>/<name>; table: <handle>/<name>/<schema>.<table>; "
    "report: <handle>/<slug>, or the id of a map or dashboard"
)


_client = reports._client


def _emit(args: argparse.Namespace, columns: tuple[str, ...], rows: list[tuple]) -> None:
    from queria.cli import _emit_rows

    _emit_rows(columns, rows, args.format, args.out)


def run_star_list(args: argparse.Namespace) -> int:
    rows = [
        (s.get("kind"), s.get("ref"), s.get("title"), f"{api.base_url()}{s.get('path', '')}")
        for s in _client(args).list_stars()
    ]
    _emit(args, ("kind", "ref", "title", "url"), rows)
    return 0


def _star_target(kind: str, ref: str) -> tuple[str, str]:
    parts = ref.split("/")
    if kind in ("map", "dashboard"):
        if not _UUID_RE.match(ref):
            raise api.ApiError(f"name a {kind} by the id in its URL, not {ref!r}")
        return "report", ref
    if kind == "report":
        if not _UUID_RE.match(ref):
            reports.parse_ref(ref)
        return "report", ref
    if kind == "dataset" and len(parts) == 2:
        api.validate_handle(parts[0])
        return kind, ref
    if kind == "table" and len(parts) == 3:
        schema, _, table = parts[2].partition(".")
        if _IDENTIFIER_RE.match(schema) and _IDENTIFIER_RE.match(table):
            api.validate_handle(parts[0])
            return kind, ref
    form = "<handle>/<name>" if kind == "dataset" else "<handle>/<name>/<schema>.<table>"
    raise api.ApiError(f"name the {kind} as {form}, not {ref!r}")


def _run_star(args: argparse.Namespace, starred: bool) -> int:
    kind, ref = _star_target(args.kind, args.ref)
    result = _client(args).set_star(kind, ref, starred)
    verb = "Starred" if starred else "Unstarred"
    print(f"{verb} {args.kind} {args.ref} ({result.get('count', 0)} stars).")
    return 0


def run_follow_list(args: argparse.Namespace) -> int:
    rows = [
        (f.get("handle"), f.get("display_name"), f.get("followed_at"))
        for f in _client(args).list_following()
    ]
    _emit(args, ("handle", "display_name", "followed_at"), rows)
    return 0


def _run_follow(args: argparse.Namespace, following: bool) -> int:
    handle = api.validate_handle(args.handle)
    result = _client(args).set_follow(handle, following)
    verb = "Following" if following else "Unfollowed"
    print(f"{verb} {handle} ({result.get('followers', 0)} followers).")
    return 0


def _comments(args: argparse.Namespace, handle: str, slug: str) -> list[dict[str, Any]]:
    try:
        return _client(args, anonymous=True).list_comments(handle, slug)
    except api.ApiError as exc:
        if exc.status != 401:
            raise
        return api.Client("", anonymous=True).list_comments(handle, slug)


def run_comment_list(args: argparse.Namespace) -> int:
    handle, slug = reports.parse_ref(args.report)
    rows = [
        (
            c.get("id"),
            (c.get("author") or {}).get("handle"),
            c.get("created_at"),
            c.get("body"),
            c.get("can_delete"),
        )
        for c in _comments(args, handle, slug)
    ]
    _emit(args, ("id", "author", "created_at", "body", "can_delete"), rows)
    return 0


def run_comment_delete(args: argparse.Namespace) -> int:
    if not manage._confirm(f"Delete comment {args.id} for everyone?", args.yes):
        print("Nothing was deleted.", file=sys.stderr)
        return 1
    _client(args).delete_comment(args.id)
    print(f"Deleted comment {args.id}.")
    return 0


_HANDLERS = {
    ("star", "list"): run_star_list,
    ("star", "add"): lambda args: _run_star(args, True),
    ("star", "remove"): lambda args: _run_star(args, False),
    ("follow", "list"): run_follow_list,
    ("follow", "add"): lambda args: _run_follow(args, True),
    ("follow", "remove"): lambda args: _run_follow(args, False),
    ("report", "list"): run_comment_list,
    ("report", "delete"): run_comment_delete,
}

COMMANDS = ("star", "follow")


def run(args: argparse.Namespace) -> int:
    """`star`, `follow`, and `report comment` (its verb in `social_command`)."""
    try:
        return _HANDLERS[(args.command, args.social_command)](args)
    except api.ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        if exc.code == "insufficient_scope":
            print(
                "Run `queria login` again for a token that can change data.",
                file=sys.stderr,
            )
        return 1
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def add_parser(sub: Any) -> None:
    from queria.cli import _add_output_args

    p_star = sub.add_parser("star", help="list, add or remove your stars")
    star_sub = p_star.add_subparsers(dest="social_command", required=True)
    _add_output_args(star_sub.add_parser("list", help="list what you have starred"))
    for name, help_text in (("add", "star something"), ("remove", "remove a star")):
        p = star_sub.add_parser(name, help=help_text)
        p.add_argument("kind", choices=STAR_KINDS)
        p.add_argument("ref", help=_REF_HELP)

    p_follow = sub.add_parser("follow", help="list, add or remove the accounts you follow")
    follow_sub = p_follow.add_subparsers(dest="social_command", required=True)
    _add_output_args(follow_sub.add_parser("list", help="list the accounts you follow"))
    for name, help_text in (("add", "follow an account"), ("remove", "stop following an account")):
        follow_sub.add_parser(name, help=help_text).add_argument("handle")


def add_comment_parser(report_sub: Any) -> None:
    """`queria report comment list|delete`."""
    from queria.cli import _add_output_args

    p_comment = report_sub.add_parser(
        "comment",
        help="read a public report's comments, or delete one",
        description="Comments are written on queria.io; here you can read and delete them.",
    )
    comment_sub = p_comment.add_subparsers(dest="social_command", required=True)
    p_list = comment_sub.add_parser("list", help="list a public report's comments, oldest first")
    p_list.add_argument("report", metavar="handle/slug")
    _add_output_args(p_list)
    p_delete = comment_sub.add_parser(
        "delete", help="delete a comment you wrote, or one on a report of your account"
    )
    p_delete.add_argument("id", help="the comment's id, from `queria report comment list`")
    p_delete.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")
