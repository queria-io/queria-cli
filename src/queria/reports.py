"""Reports: Markdown documents with SQL and charts, served at /reports/<handle>/<slug>."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from queria import api, auth, manage

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SLUG_MAX_LENGTH = 100

VISIBILITIES = ("private", "members", "public")

IMAGE_REF_RE = re.compile(
    r"!\[[^\]]*\]\(\s*(?:\./)?([a-z0-9][a-z0-9_-]{0,63}\.(?:png|webp|jpg))\s*(?:\"[^\"]*\")?\s*\)"
)


def validate_slug(value: str) -> str:
    if len(value) > SLUG_MAX_LENGTH or not SLUG_RE.match(value):
        raise api.ApiError(
            f"{value!r} is not a usable report slug: lowercase letters, digits "
            f"and single hyphens, up to {SLUG_MAX_LENGTH} characters."
        )
    return value


def parse_ref(value: str) -> tuple[str, str]:
    """`alice/report` -> `('alice', 'report')`."""
    handle, sep, slug = value.rpartition("/")
    if not sep:
        raise api.ApiError("name the report with its account: <handle>/<slug>")
    return api.validate_handle(handle), validate_slug(slug)


def slug_from_path(path: Path) -> str:
    """`report.md` -> `report`; `report/index.md` -> `report`, as articles are kept."""
    stem = path.resolve().parent.name if path.stem == "index" else path.stem
    return stem.lower().replace("_", "-")


def report_url(report: dict[str, Any]) -> str:
    return f"{api.base_url()}{report.get('path') or ''}"


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise api.ApiError(f"could not read {path} ({exc.strerror})") from exc


OG_IMAGE_NAME = "og.webp"


def figure_files(source: str, folder: Path) -> list[Path]:
    """The images that go up with the Markdown: `og.webp`, then the ones it shows by name."""
    names = dict.fromkeys([OG_IMAGE_NAME, *IMAGE_REF_RE.findall(source)])
    return [folder / name for name in names if (folder / name).is_file()]


def _upload_figures(client: api.Client, handle: str, slug: str, file: str, source: str) -> None:
    for path in figure_files(source, Path(file).parent):
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise api.ApiError(f"could not read {path} ({exc.strerror})") from exc
        image = client.put_report_image(handle, slug, path.name, data)
        state = "unchanged" if image.get("unchanged") else "uploaded"
        print(f"{path.name}: {state}", file=sys.stderr)


def _client(args: argparse.Namespace, *, anonymous: bool = False) -> api.Client:
    token, _ = auth.resolve_token(getattr(args, "token", None))
    return api.Client(token or "", anonymous=anonymous)


def _visibility(args: argparse.Namespace) -> str | None:
    return next((v for v in VISIBILITIES if getattr(args, v, False)), None)


def run_create(args: argparse.Namespace) -> int:
    """Like `gh gist create`: a new report from a file, its URL on stdout."""
    slug = validate_slug(args.slug or slug_from_path(Path(args.file)))
    owner = api.validate_handle(args.owner) if args.owner else None
    source = _read(args.file)
    client = _client(args)
    if figure_files(source, Path(args.file).parent):
        if owner is None:
            raise api.ApiError("the report shows images: give --owner so they can go up first")
        _upload_figures(client, owner, slug, args.file, source)
    report = client.create_report(slug, source, owner=owner, visibility=_visibility(args))
    print(f"Created {report.get('full_name')} ({report.get('visibility')}).", file=sys.stderr)
    print(report_url(report))
    return 0


def run_edit(args: argparse.Namespace) -> int:
    """Replace a report's Markdown with a file, change who can see it, or both."""
    handle, slug = parse_ref(args.report)
    source = _read(args.file) if args.file else None
    visibility = _visibility(args)
    if source is None and visibility is None:
        raise api.ApiError("nothing to change: give a file, a visibility, or both")
    client = _client(args)
    if source is not None:
        _upload_figures(client, handle, slug, args.file, source)
    report = client.update_report(handle, slug, source=source, visibility=visibility)
    print(f"Updated {report.get('full_name')} ({report.get('visibility')}).", file=sys.stderr)
    print(report_url(report))
    return 0


def run_view(args: argparse.Namespace) -> int:
    """Print the report's Markdown, which `edit` takes back after changes."""
    handle, slug = parse_ref(args.report)
    source = _client(args, anonymous=True).get_report(handle, slug).get("source", "")
    if args.out:
        try:
            Path(args.out).write_text(source, encoding="utf-8")
        except OSError as exc:
            raise api.ApiError(f"could not write {args.out} ({exc.strerror})") from exc
        print(f"Wrote {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(source)
    return 0


def run_delete(args: argparse.Namespace) -> int:
    handle, slug = parse_ref(args.report)
    if not manage._confirm(f"Delete {handle}/{slug} for everyone?", args.yes):
        print("Nothing was deleted.", file=sys.stderr)
        return 1
    _client(args).delete_report(handle, slug)
    print(f"Deleted {handle}/{slug}.")
    return 0


LIST_COLUMNS = ("report", "title", "visibility", "updated_at")


def run_list(args: argparse.Namespace) -> int:
    """Like `gh repo list`: the reports of every account you belong to, drafts included."""
    from queria.cli import _emit_rows

    owner = api.validate_handle(args.owner) if args.owner else None
    rows = [
        (p.get("full_name"), p.get("title"), p.get("visibility"), p.get("updated_at"))
        for p in _client(args).list_reports(owner)
    ]
    _emit_rows(LIST_COLUMNS, rows, args.format, args.out)
    return 0


def run_open(args: argparse.Namespace) -> int:
    """Like `gh browse`: the report in a browser, its URL on stdout either way."""
    import webbrowser

    handle, slug = parse_ref(args.report)
    url = f"{api.base_url()}/reports/{handle}/{slug}"
    print(url)
    if not args.no_browser:
        webbrowser.open(url)
    return 0


_HANDLERS = {
    "list": run_list,
    "open": run_open,
    "create": run_create,
    "edit": run_edit,
    "view": run_view,
    "delete": run_delete,
}


def run(args: argparse.Namespace) -> int:
    if args.report_command == "comment":
        from queria import social

        return social.run(args)
    if args.report_command in ("share", "transfer"):
        from queria import sharing

        return sharing.run(args)
    try:
        return _HANDLERS[args.report_command](args)
    except api.ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _add_visibility(parser: argparse.ArgumentParser, private_help: str) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--public", action="store_true", help="anyone can read it")
    group.add_argument(
        "--members", action="store_true", help="members of the owning account only"
    )
    group.add_argument("--private", action="store_true", help=private_help)


def add_parser(sub: Any) -> None:
    p_report = sub.add_parser(
        "report",
        help="list, view, create, edit or delete reports (Markdown with SQL and charts)",
        description=(
            "Reports are Markdown documents with SQL and chart code blocks, "
            "served at https://queria.io/reports/<handle>/<slug>. "
            "`queria docs show reports` describes the format."
        ),
    )
    report_sub = p_report.add_subparsers(dest="report_command", required=True)

    from queria.cli import _add_output_args

    p_list = report_sub.add_parser("list", help="list the reports of your accounts, drafts included")
    p_list.add_argument("--owner", help="only this account's reports")
    _add_output_args(p_list)

    p_open = report_sub.add_parser("open", help="open a report in the browser")
    p_open.add_argument("report", metavar="handle/slug")
    p_open.add_argument(
        "--no-browser", action="store_true", help="only print the URL"
    )

    p_create = report_sub.add_parser("create", help="create a report from a Markdown file")
    p_create.add_argument("file", help="the report's Markdown, front matter included")
    p_create.add_argument(
        "--slug", help="the last part of its URL (default: the file name)"
    )
    p_create.add_argument("--owner", help="the account to create it in (default: your own)")
    _add_visibility(p_create, "only you (the default)")

    p_edit = report_sub.add_parser(
        "edit", help="replace a report's Markdown with a file, or change its visibility"
    )
    p_edit.add_argument("report", metavar="handle/slug")
    p_edit.add_argument("file", nargs="?", help="the new Markdown (default: keep it)")
    _add_visibility(p_edit, "only you")

    p_view = report_sub.add_parser("view", help="print a report's Markdown")
    p_view.add_argument("report", metavar="handle/slug")
    p_view.add_argument("--out", help="write to this file instead of stdout")

    p_delete = report_sub.add_parser("delete", help="delete a report")
    p_delete.add_argument("report", metavar="handle/slug")
    p_delete.add_argument(
        "--yes", "-y", action="store_true", help="do not ask for confirmation"
    )

    from queria import sharing

    sharing.add_parsers(report_sub, "report")

    from queria import social

    social.add_comment_parser(report_sub)
