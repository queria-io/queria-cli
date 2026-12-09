"""Dashboards: block documents saved on queria.io."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from queria import api, auth, manage

VISIBILITIES = ("private", "members", "public")


@dataclass(frozen=True)
class Kind:
    command: str
    path: str
    key: str
    noun: str


KINDS = (
    Kind("dashboard", "dashboards", "dashboard", "dashboard"),
)

_BY_COMMAND = {k.command: k for k in KINDS}

LIST_COLUMNS = ("id", "title", "owner", "visibility", "updated_at")

ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def _id(value: str) -> str:
    if not ID_RE.match(value):
        raise api.ApiError(f"{value!r} is not an id: `list` shows them")
    return value


def _reader(args: argparse.Namespace) -> api.Client:
    token, _ = auth.resolve_token(getattr(args, "token", None))
    return api.Client(token or "", anonymous=True)


def _client(args: argparse.Namespace) -> api.Client:
    try:
        return manage._client(args)
    except manage.CommandError as exc:
        raise api.ApiError(str(exc)) from exc


def _url(kind: Kind, item: dict[str, Any]) -> str:
    return f"{api.base_url()}/{kind.path}/{item.get('id')}"


def _read_doc(path: str) -> dict[str, Any]:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise api.ApiError(f"could not read {path} ({exc.strerror})") from exc
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise api.ApiError(f"{path} is not JSON ({exc.msg}, line {exc.lineno})") from exc
    if not isinstance(doc, dict):
        raise api.ApiError(f"{path} must hold a JSON object (the document)")
    return doc


def _visibility(args: argparse.Namespace) -> str | None:
    return next((v for v in VISIBILITIES if getattr(args, v, False)), None)


def _get(client: api.Client, kind: Kind, item_id: str) -> dict[str, Any]:
    return client.request("GET", f"/api/{kind.path}/{item_id}").get(kind.key, {})


def run_list(kind: Kind, args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    owner = api.validate_handle(args.owner) if args.owner else None
    items = _client(args).request("GET", f"/api/{kind.path}").get(kind.path, [])
    rows = [
        (i.get("id"), i.get("title"), i.get("handle"), i.get("visibility"), i.get("updated_at"))
        for i in items
        if owner is None or i.get("handle") == owner
    ]
    _emit_rows(LIST_COLUMNS, rows, args.format, args.out)
    return 0


def run_view(kind: Kind, args: argparse.Namespace) -> int:
    """The document as JSON, which `edit` takes back after changes."""
    item = _get(_reader(args), kind, _id(args.id))
    text = json.dumps(item.get("doc"), ensure_ascii=False, indent=2) + "\n"
    if args.out:
        try:
            Path(args.out).write_text(text, encoding="utf-8")
        except OSError as exc:
            raise api.ApiError(f"could not write {args.out} ({exc.strerror})") from exc
        print(f"Wrote {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    revision = item.get("revision")
    print(f"revision: {revision}", file=sys.stderr)
    return 0


def run_create(kind: Kind, args: argparse.Namespace) -> int:
    doc = _read_doc(args.file)
    title = args.title or doc.get("title")
    if not isinstance(title, str) or not title.strip():
        raise api.ApiError(f"give the {kind.noun} a title: --title, or `title` in the JSON")
    body: dict[str, Any] = {"title": title, "doc": doc}
    if args.owner:
        body["owner"] = api.validate_handle(args.owner)
    if (visibility := _visibility(args)) is not None:
        body["visibility"] = visibility
    item = _client(args).request("POST", f"/api/{kind.path}", body).get(kind.key, {})
    print(f"Created {kind.noun} {item.get('id')} ({item.get('visibility')}).", file=sys.stderr)
    print(_url(kind, item))
    return 0


def run_edit(kind: Kind, args: argparse.Namespace) -> int:
    body: dict[str, Any] = {}
    if args.file:
        doc = _read_doc(args.file)
        body["doc"] = doc
        if isinstance(doc.get("title"), str):
            body["title"] = doc["title"]
    if args.title:
        body["title"] = args.title
    if (visibility := _visibility(args)) is not None:
        body["visibility"] = visibility
    if not body:
        raise api.ApiError("nothing to change: give a file, a title, a visibility, or some of them")
    if args.revision:
        body["revision"] = args.revision
    path = f"/api/{kind.path}/{_id(args.id)}"
    try:
        item = _client(args).request("PATCH", path, body).get(kind.key, {})
    except api.ApiError as exc:
        if exc.code == "stale_revision":
            raise api.ApiError(
                f"the {kind.noun} has changed since that revision. `view` it again and redo the edit"
            ) from exc
        raise
    print(f"Updated {kind.noun} {item.get('id')} ({item.get('visibility')}).", file=sys.stderr)
    print(_url(kind, item))
    return 0


def run_delete(kind: Kind, args: argparse.Namespace) -> int:
    _id(args.id)
    if not manage._confirm(f"Delete {kind.noun} {args.id} for everyone?", args.yes):
        print("Nothing was deleted.", file=sys.stderr)
        return 1
    _client(args).request("DELETE", f"/api/{kind.path}/{args.id}")
    print(f"Deleted {kind.noun} {args.id}.")
    return 0


def run_open(kind: Kind, args: argparse.Namespace) -> int:
    import webbrowser

    url = _url(kind, {"id": _id(args.id)})
    print(url)
    if not args.no_browser:
        webbrowser.open(url)
    return 0


_HANDLERS = {
    "list": run_list,
    "view": run_view,
    "create": run_create,
    "edit": run_edit,
    "delete": run_delete,
    "open": run_open,
}


def run(args: argparse.Namespace) -> int:
    try:
        return _HANDLERS[args.view_command](_BY_COMMAND[args.command], args)
    except api.ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _add_visibility(parser: argparse.ArgumentParser, private_help: str) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--public", action="store_true", help="anyone can read it")
    group.add_argument("--members", action="store_true", help="members of the owning account only")
    group.add_argument("--private", action="store_true", help=private_help)


def add_parsers(sub: Any) -> None:
    from queria.cli import _add_output_args

    for kind in KINDS:
        plural = f"{kind.noun}s"
        p = sub.add_parser(
            kind.command,
            help=f"list, view, create, edit or delete {plural}",
            description=(
                f"{plural.capitalize()} are JSON block documents saved on queria.io, "
                f"served at https://queria.io/{kind.path}/<id>. `view` prints the "
                f"document and `edit` takes it back."
            ),
        )
        s = p.add_subparsers(dest="view_command", required=True)

        p_list = s.add_parser("list", help=f"list the {plural} of your accounts, private ones included")
        p_list.add_argument("--owner", help=f"only this account's {plural}")
        _add_output_args(p_list)

        p_view = s.add_parser("view", help=f"print a {kind.noun}'s document as JSON")
        p_view.add_argument("id")
        p_view.add_argument("--out", help="write to this file instead of stdout")

        p_create = s.add_parser("create", help=f"create a {kind.noun} from a JSON document")
        p_create.add_argument("file", help="the document as JSON, or - for stdin")
        p_create.add_argument("--title", help="its title (default: `title` in the JSON)")
        p_create.add_argument("--owner", help="the account to create it in (default: your own)")
        _add_visibility(p_create, "only you (the default)")

        p_edit = s.add_parser(
            "edit", help=f"replace a {kind.noun}'s document, or change its title or visibility"
        )
        p_edit.add_argument("id")
        p_edit.add_argument("file", nargs="?", help="the new document as JSON, or - for stdin")
        p_edit.add_argument("--title", help="the new title")
        p_edit.add_argument(
            "--revision",
            help="the revision `view` printed: refuse the edit if it has changed since",
        )
        _add_visibility(p_edit, "only you")

        p_delete = s.add_parser("delete", help=f"delete a {kind.noun}")
        p_delete.add_argument("id")
        p_delete.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")

        p_open = s.add_parser("open", help=f"open a {kind.noun} in the browser")
        p_open.add_argument("id")
        p_open.add_argument("--no-browser", action="store_true", help="only print the URL")
