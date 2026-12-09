"""`queria dataset issue`: report problems in a dataset's data or ask for changes."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from queria import api, auth, manage

ISSUE_COLUMNS = ("number", "title", "state", "author", "comments", "updated_at")


def _base(client: api.Client, value: str) -> tuple[api.Dataset, str]:
    dataset = manage._resolve(client, value)
    return dataset, f"/api/datasets/{dataset.handle}/{dataset.name}"


def _number(value: str) -> int:
    try:
        number = int(value.removeprefix("#"))
    except ValueError:
        number = 0
    if number < 1:
        raise api.ApiError(f"{value!r} is not a number")
    return number


def _reader(args: argparse.Namespace) -> api.Client:
    if "/" in args.dataset:
        token, _ = auth.resolve_token(getattr(args, "token", None))
        return api.Client(token or "", anonymous=True)
    return manage._client(args)


def _all_issues(client: api.Client, base: str, state: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    page = 1
    while True:
        reply = client.request("GET", f"{base}/issues?state={state}&page={page}")
        rows = reply.get("issues") or []
        issues.extend(rows)
        if not rows or len(issues) >= int(reply.get(state) or 0):
            return issues
        page += 1


def _issue_list(args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    client = _reader(args)
    _, base = _base(client, args.dataset)
    issues = _all_issues(client, base, args.state)
    rows = [
        (i.get("number"), i.get("title"), i.get("state"), i.get("author"), i.get("commentCount"), i.get("updatedAt"))
        for i in issues
    ]
    _emit_rows(ISSUE_COLUMNS, rows, args.format, args.out)
    return 0


def _issue_view(args: argparse.Namespace) -> int:
    client = _reader(args)
    _, base = _base(client, args.dataset)
    reply = client.request("GET", f"{base}/issues/{_number(args.number)}")
    if args.format == "json":
        print(json.dumps(reply, ensure_ascii=False, indent=2))
        return 0
    i: dict[str, Any] = reply.get("issue", {})
    state = i.get("state")
    if i.get("closeReason"):
        state = f"{state} ({i['closeReason']})"
    print(f"#{i.get('number')} {i.get('title')}")
    print(f"state: {state}  author: {i.get('author')}  created: {i.get('createdAt')}")
    if i.get("body"):
        print()
        print(i["body"])
    for c in reply.get("comments") or []:
        print()
        print(f"--- {c.get('author')}  {c.get('createdAt')}")
        print(c.get("body") or "")
    return 0


def _issue_create(args: argparse.Namespace) -> int:
    client = manage._client(args)
    dataset, base = _base(client, args.dataset)
    created = client.request("POST", f"{base}/issues", {"title": args.title, "body": args.body or ""})
    number = created.get("number")
    print(f"Opened #{number} on {dataset.slug}.", file=sys.stderr)
    print(f"{api.base_url()}/datasets/{dataset.slug}?tab=issues&issue={number}")
    return 0


def _issue_comment(args: argparse.Namespace) -> int:
    client = manage._client(args)
    dataset, base = _base(client, args.dataset)
    number = _number(args.number)
    client.request("POST", f"{base}/issues/{number}/comments", {"body": args.body})
    print(f"Commented on #{number} on {dataset.slug}.")
    return 0


def _issue_state(state: str):
    def run(args: argparse.Namespace) -> int:
        client = manage._client(args)
        dataset, base = _base(client, args.dataset)
        number = _number(args.number)
        body = {"state": state, **({"reason": args.reason} if state == "closed" else {})}
        client.request("PATCH", f"{base}/issues/{number}", body)
        print(f"#{number} on {dataset.slug} is now {state}.")
        return 0

    return run


_HANDLERS = {
    "list": _issue_list,
    "view": _issue_view,
    "create": _issue_create,
    "comment": _issue_comment,
    "close": _issue_state("closed"),
    "reopen": _issue_state("open"),
}


def run(args: argparse.Namespace) -> int:
    try:
        return _HANDLERS[args.issue_command](args)
    except (manage.CommandError, api.ApiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def add_parsers(dataset_sub: Any) -> None:
    from queria.cli import _add_output_args

    target = {"metavar": "name|handle/name", "help": "the dataset"}

    p_issue = dataset_sub.add_parser(
        "issue",
        help="list, view, create, comment on, close or reopen issues",
        description=(
            "Issues report problems in a dataset's data (a wrong, missing or stale "
            "value) or ask for changes. Everyone who can read the dataset sees them."
        ),
    )
    s = p_issue.add_subparsers(dest="issue_command", required=True)

    p_list = s.add_parser("list", help="list a dataset's issues, newest first")
    p_list.add_argument("dataset", **target)
    p_list.add_argument("--state", choices=("open", "closed"), default="open", help="default: open")
    _add_output_args(p_list)

    p_view = s.add_parser("view", help="show an issue and its comments")
    p_view.add_argument("dataset", **target)
    p_view.add_argument("number")
    p_view.add_argument(
        "--format", choices=("json",), help="json prints the whole response (default: text)"
    )

    p_create = s.add_parser("create", help="open an issue")
    p_create.add_argument("dataset", **target)
    p_create.add_argument("--title", required=True)
    p_create.add_argument(
        "--body", help="the table and column, the value you found and the value you expected"
    )

    p_comment = s.add_parser("comment", help="comment on an issue")
    p_comment.add_argument("dataset", **target)
    p_comment.add_argument("number")
    p_comment.add_argument("--body", required=True)

    p_close = s.add_parser("close", help="close an issue (its author or people who can write to the dataset)")
    p_close.add_argument("dataset", **target)
    p_close.add_argument("number")
    p_close.add_argument(
        "--reason", choices=("completed", "not_planned"), default="completed", help="default: completed"
    )

    p_reopen = s.add_parser("reopen", help="reopen a closed issue")
    p_reopen.add_argument("dataset", **target)
    p_reopen.add_argument("number")
