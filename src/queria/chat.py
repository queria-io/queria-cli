"""`queria chat`: the queria.io AI chat (https://queria.io/chat) in a terminal."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import webbrowser
from typing import Any, Callable, Iterator

from queria import api, auth, reports

REFUSALS = {
    "login": "the token is no longer valid. Run `queria login` again.",
    "pro": "the AI chat is not available on your plan.",
    "allowance": "your weekly credit allowance is used up.",
    "free_used": "your free allowance for the AI chat is used up.",
    "free_pool_used": "the free AI chat is unavailable this month.",
    "limited": "too many questions at once. Wait a moment and ask again.",
    "too_large": "the conversation is too long. Start a new one.",
    "too_many_rounds": "the AI stopped before it finished. Ask it to continue.",
    "model_failed": "the AI model failed to answer.",
    "allowance_used": "your weekly credit allowance is used up.",
}

VIEWS = {"report": "Report", "dashboard": "Dashboard", "map": "Map"}

TABLE_ROWS = 20


def chat_url(conversation_id: str) -> str:
    return f"{api.base_url()}/chat/{conversation_id}"


def absolute(url: str) -> str:
    return f"{api.base_url()}{url}" if url.startswith("/") else url


def create_conversation(client: api.Client) -> str:
    return str(client.request("POST", "/api/conversations", {"kind": "chat"})["id"])


def ask(
    client: api.Client, conversation_id: str, content: str, model: str | None
) -> Iterator[dict[str, Any]]:
    body = {"content": content, **({"model": model} if model else {})}
    return client.stream(f"/api/conversations/{conversation_id}/messages", body)


def failure_of(event: dict[str, Any]) -> str | None:
    """The message for an event that ends the answer without one."""
    if event.get("type") not in ("refused", "error"):
        return None
    code = str(event.get("code") or "failed")
    return REFUSALS.get(code, f"the AI chat failed ({code}).")


def print_table(table: dict[str, Any]) -> None:
    from queria.cli import _print_table

    rows = [tuple(row) for row in table.get("rows") or []]
    print(f"\n{table.get('title') or ''}")
    _print_table(table.get("columns") or [], rows[:TABLE_ROWS], sys.stdout)
    if len(rows) > TABLE_ROWS:
        print(f"... {len(rows) - TABLE_ROWS} more rows")


def show(event: dict[str, Any], elapsed: float, open_artifacts: bool, shown: set[str]) -> None:
    """Print one event for a person."""
    kind = event.get("type")
    if kind == "text":
        print((event.get("text") or "").rstrip("\n"), flush=True)
    elif kind == "tool":
        print(f"· {event.get('name')} ({elapsed:.1f}s)", file=sys.stderr)
    elif kind == "tool_error":
        print(f"· {event.get('name')} failed: {event.get('error')}", file=sys.stderr)
    elif kind == "step":
        print(f"· {event.get('text')}", file=sys.stderr)
    elif kind == "table":
        print_table(event.get("table") or {})
    elif kind == "artifact":
        artifact = event.get("artifact") or {}
        report = str(artifact.get("report") or "")
        if report in shown:
            return
        shown.add(report)
        url = absolute(str(artifact.get("url") or ""))
        view = VIEWS.get(str(artifact.get("view")), "Report")
        print(f"\n{view}: {artifact.get('title') or ''}\n{url}")
        if open_artifacts:
            webbrowser.open(url)


def emit_json(event: dict[str, Any], elapsed: float) -> None:
    print(json.dumps({**event, "elapsed_ms": round(elapsed * 1000)}, ensure_ascii=False))
    sys.stdout.flush()


TERMINAL = ("done", "error", "refused")


def answer(
    events: Iterator[dict[str, Any]],
    render: Callable[[dict[str, Any], float], None],
    clock: Callable[[], float] = time.monotonic,
) -> str | None:
    """Render an answer as it streams."""
    start = clock()
    failure = None
    ended = False
    for event in events:
        render(event, clock() - start)
        failure = failure or failure_of(event)
        ended = ended or event.get("type") in TERMINAL
    if not ended:
        return failure or "the answer was cut off before it finished. Ask again."
    return failure


def turn(client: api.Client, conversation_id: str, content: str, args: argparse.Namespace) -> int:
    shown: set[str] = set()
    render: Callable[[dict[str, Any], float], None] = (
        emit_json if args.format == "jsonl" else lambda e, t: show(e, t, args.open, shown)
    )
    failure = answer(ask(client, conversation_id, content, args.model), render)
    if failure:
        print(f"error: {failure}", file=sys.stderr)
        return 1
    return 0


def interactive(client: api.Client, conversation_id: str, args: argparse.Namespace) -> int:
    print("Type a question. /exit or Ctrl-D ends; Ctrl-C stops an answer.", file=sys.stderr)
    while True:
        try:
            content = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return 0
        if content in ("/exit", "/quit"):
            return 0
        if not content:
            continue
        try:
            turn(client, conversation_id, content, args)
        except KeyboardInterrupt:
            print("\n(stopped)", file=sys.stderr)
        except api.ApiError as exc:
            print(f"error: {exc}", file=sys.stderr)


def run_list(client: api.Client, args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    listed = client.request("GET", "/api/conversations?kind=chat").get("conversations") or []
    rows = [(c.get("id"), c.get("title"), c.get("updated_at")) for c in listed]
    _emit_rows(("id", "title", "updated_at"), rows, args.format, args.out)
    return 0


def question_of(args: argparse.Namespace) -> str:
    """The question from the arguments, else from a pipe."""
    if args.prompt:
        return " ".join(args.prompt).strip()
    return "" if sys.stdin.isatty() else sys.stdin.read().strip()


CONVERSATION_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def conversation_of(client: api.Client, args: argparse.Namespace) -> str:
    if args.resume:
        if not CONVERSATION_ID_RE.match(args.resume):
            raise api.ApiError(f"{args.resume!r} is not a conversation ID. `queria chat --list` shows them.")
        return str(args.resume)
    last = auth.last_chat() if args.continue_ else None
    if args.continue_ and not last:
        raise api.ApiError("no earlier conversation to continue. Ask without --continue.")
    return last or create_conversation(client)


def run(args: argparse.Namespace) -> int:
    try:
        client = reports._client(args)
        if args.list:
            return run_list(client, args)
        if args.out or args.format not in (None, "table", "jsonl"):
            raise api.ApiError(
                "an answer prints as text, or with --format jsonl as one event per line; "
                "the other formats and --out are for --list"
            )
        content = question_of(args)
        if not content and not sys.stdin.isatty():
            raise api.ApiError("no question: give one as an argument or on stdin")
        conversation_id = conversation_of(client, args)
        auth.set_last_chat(conversation_id)
        if args.format == "jsonl":
            emit_json({"type": "conversation", "id": conversation_id, "url": chat_url(conversation_id)}, 0)
        else:
            print(chat_url(conversation_id), file=sys.stderr)
        return turn(client, conversation_id, content, args) if content else interactive(client, conversation_id, args)
    except api.ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n(stopped)", file=sys.stderr)
        return 130


def add_parser(sub: Any) -> None:
    from queria.cli import _add_output_args

    p_chat = sub.add_parser(
        "chat",
        help="ask the queria.io AI chat (one question, or a conversation)",
        description=(
            "Asks the AI chat at https://queria.io/chat. With a question, answers it and "
            "exits; without one in a terminal, starts a conversation. Conversations are "
            "the same ones the browser lists, and use your weekly credit allowance."
        ),
    )
    p_chat.add_argument("prompt", nargs="*", help="the question (default: stdin, or a conversation)")
    p_chat.add_argument(
        "-c", "--continue", dest="continue_", action="store_true",
        help="continue the last conversation",
    )
    p_chat.add_argument("-r", "--resume", metavar="ID", help="continue this conversation")
    p_chat.add_argument("--list", action="store_true", help="list your conversations")
    p_chat.add_argument("--open", action="store_true", help="open saved reports in the browser")
    p_chat.add_argument(
        "--model", help="the model to answer with, where queria.io offers a choice (staging)"
    )
    _add_output_args(p_chat)
