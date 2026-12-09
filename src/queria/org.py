"""`queria org`: organizations, their members, invitations, teams and tokens."""

from __future__ import annotations

import argparse
import sys
import urllib.parse
from typing import Any

from queria import api, auth, manage

REFRESH = "queria auth refresh --scopes accounts:admin"

_MISSING_SCOPE = (
    "this needs the organization admin token, which lasts 1 hour. "
    f"Run `{REFRESH}` (it opens a browser for a person to approve), then run "
    "this again."
)


def _read_client(args: argparse.Namespace) -> api.Client:
    token, _ = auth.resolve_token(getattr(args, "token", None))
    return api.Client(token or "")


def _write_client(args: argparse.Namespace) -> api.Client:
    token, source = auth.resolve_token(getattr(args, "token", None))
    if source in ("flag", "env"):
        return api.Client(token or "")
    admin, _ = auth.admin_token()
    return api.Client(admin or token or "")


def _call(client: api.Client, method: str, path: str, body: Any = None) -> Any:
    try:
        return client.request(method, path, body)
    except api.ApiError as exc:
        if exc.code == "insufficient_scope":
            raise api.ApiError(_MISSING_SCOPE) from exc
        raise


def _org(value: str) -> str:
    return api.validate_handle(value)


def _segment(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def _team_id(client: api.Client, org: str, team: str) -> str:
    teams = _call(client, "GET", f"/api/orgs/{org}/teams").get("teams", [])
    for candidate in teams:
        if team in (candidate.get("id"), candidate.get("name")):
            return _segment(str(candidate["id"]))
    raise api.ApiError(f"{org} has no team {team!r}. `queria org teams list {org}` shows them.")


def _emit(args: argparse.Namespace, columns: tuple[str, ...], rows: list[tuple]) -> None:
    from queria.cli import _emit_rows

    _emit_rows(columns, rows, args.format, args.out)


def _done(message: str) -> int:
    print(message, file=sys.stderr)
    return 0


def run_list(args: argparse.Namespace) -> int:
    orgs = _call(_read_client(args), "GET", "/api/orgs").get("orgs", [])
    _emit(args, ("org", "name", "role"), [(o["handle"], o.get("display_name"), o["role"]) for o in orgs])
    return 0


def run_view(args: argparse.Namespace) -> int:
    org = _call(_read_client(args), "GET", f"/api/orgs/{_org(args.org)}")["org"]
    links = ", ".join(link.get("url", "") for link in org.get("links") or [])
    columns = ("org", "name", "description", "homepage", "links", "role")
    row = (org["handle"], org.get("display_name"), org.get("description"), org.get("homepage"), links, org["role"])
    _emit(args, columns, [row])
    return 0


def run_edit(args: argparse.Namespace) -> int:
    body = {
        key: value
        for key, value in (
            ("display_name", args.name),
            ("description", args.description),
            ("homepage", args.homepage),
        )
        if value is not None
    }
    if not body:
        raise api.ApiError("nothing to change: give --name, --description or --homepage")
    body = {key: (value or None) if key != "display_name" else value for key, value in body.items()}
    _call(_write_client(args), "PATCH", f"/api/orgs/{_org(args.org)}", body)
    return _done(f"Updated {args.org}.")


def run_members_list(args: argparse.Namespace) -> int:
    members = _call(_read_client(args), "GET", f"/api/orgs/{_org(args.org)}/members").get("members", [])
    _emit(args, ("member", "name", "role"), [(m["handle"], m.get("display_name"), m["role"]) for m in members])
    return 0


def run_members_edit(args: argparse.Namespace) -> int:
    org = _org(args.org)
    _call(_write_client(args), "PATCH", f"/api/orgs/{org}/members/{api.validate_handle(args.member)}", {"role": args.role})
    return _done(f"{args.member} is now {args.role} of {org}.")


def run_members_remove(args: argparse.Namespace) -> int:
    org = _org(args.org)
    member = api.validate_handle(args.member)
    question = (
        f"Remove {member} from {org}? The organization tokens {member} issued "
        "are revoked too."
    )
    if not manage._confirm(question, args.yes):
        print("Nothing was changed.", file=sys.stderr)
        return 1
    result = _call(_write_client(args), "DELETE", f"/api/orgs/{org}/members/{member}")
    revoked = result.get("revoked_tokens", 0)
    return _done(f"Removed {member} from {org}. Revoked {revoked} organization token(s).")


def run_invitations_list(args: argparse.Namespace) -> int:
    client = _read_client(args)
    if args.org is None:
        invitations = _call(client, "GET", "/api/user/invitations").get("invitations", [])
        rows = [(i["id"], i["org"], i["role"], i["expires_at"]) for i in invitations]
        _emit(args, ("id", "org", "role", "expires_at"), rows)
        return 0
    invitations = _call(client, "GET", f"/api/orgs/{_org(args.org)}/invitations").get("invitations", [])
    rows = [(i["id"], i["email"], i["role"], i["expires_at"]) for i in invitations]
    _emit(args, ("id", "email", "role", "expires_at"), rows)
    return 0


def run_invitations_create(args: argparse.Namespace) -> int:
    org = _org(args.org)
    body = {"email": args.email, "role": args.role}
    invitation = _call(_write_client(args), "POST", f"/api/orgs/{org}/invitations", body)["invitation"]
    print(invitation["id"])
    return _done(f"Invited {invitation['email']} to {org} as {invitation['role']}.")


def run_invitations_delete(args: argparse.Namespace) -> int:
    org = _org(args.org)
    if not manage._confirm(f"Revoke invitation {args.id} to {org}?", args.yes):
        print("Nothing was changed.", file=sys.stderr)
        return 1
    _call(_write_client(args), "DELETE", f"/api/orgs/{org}/invitations/{_segment(args.id)}")
    return _done(f"Revoked invitation {args.id}.")


def run_invitations_accept(args: argparse.Namespace) -> int:
    _call(_write_client(args), "POST", f"/api/user/invitations/{_segment(args.id)}/accept")
    return _done(f"Accepted invitation {args.id}. `queria org list` shows your organizations.")


def run_teams_list(args: argparse.Namespace) -> int:
    teams = _call(_read_client(args), "GET", f"/api/orgs/{_org(args.org)}/teams").get("teams", [])
    rows = [
        (t["id"], t["name"], ", ".join(f"{m['handle']} ({m['role']})" for m in t.get("members", [])))
        for t in teams
    ]
    _emit(args, ("id", "team", "members"), rows)
    return 0


def run_teams_create(args: argparse.Namespace) -> int:
    org = _org(args.org)
    team = _call(_write_client(args), "POST", f"/api/orgs/{org}/teams", {"name": args.name})["team"]
    print(team["id"])
    return _done(f"Created team {team['name']} in {org}.")


def run_teams_delete(args: argparse.Namespace) -> int:
    org = _org(args.org)
    client = _write_client(args)
    team = _team_id(client, org, args.team)
    if not manage._confirm(f"Delete team {args.team} of {org}? What was shared with it is unshared.", args.yes):
        print("Nothing was changed.", file=sys.stderr)
        return 1
    _call(client, "DELETE", f"/api/orgs/{org}/teams/{team}")
    return _done(f"Deleted team {args.team}.")


def run_team_members_add(args: argparse.Namespace) -> int:
    org = _org(args.org)
    client = _write_client(args)
    team = _team_id(client, org, args.team)
    body = {"member": api.validate_handle(args.member), "role": args.role}
    _call(client, "POST", f"/api/orgs/{org}/teams/{team}/members", body)
    if args.role == "maintainer":
        return _done(f"Added {args.member} to {args.team} as maintainer.")
    return _done(
        f"{args.member} is in {args.team}. A maintainer stays one; "
        "`queria org teams edit` changes the role."
    )


def run_team_members_edit(args: argparse.Namespace) -> int:
    org = _org(args.org)
    client = _write_client(args)
    team = _team_id(client, org, args.team)
    member = api.validate_handle(args.member)
    _call(client, "PATCH", f"/api/orgs/{org}/teams/{team}/members/{member}", {"role": args.role})
    return _done(f"{member} is now {args.role} of {args.team}.")


def run_team_members_remove(args: argparse.Namespace) -> int:
    org = _org(args.org)
    client = _write_client(args)
    team = _team_id(client, org, args.team)
    member = api.validate_handle(args.member)
    _call(client, "DELETE", f"/api/orgs/{org}/teams/{team}/members/{member}")
    return _done(f"Removed {member} from {args.team}.")


def run_tokens_list(args: argparse.Namespace) -> int:
    tokens = _call(_read_client(args), "GET", f"/api/orgs/{_org(args.org)}/tokens").get("tokens", [])
    rows = [
        (t["id"], t["name"], f"{t.get('start') or ''}...", t.get("holder"), "write" if t.get("write") else "read", t.get("last_used_at"), t.get("expires_at"))
        for t in tokens
    ]
    _emit(args, ("id", "name", "start", "holder", "access", "last_used_at", "expires_at"), rows)
    return 0


def run_tokens_delete(args: argparse.Namespace) -> int:
    org = _org(args.org)
    if not manage._confirm(f"Revoke token {args.id} of {org}? Whatever uses it stops working.", args.yes):
        print("Nothing was changed.", file=sys.stderr)
        return 1
    _call(_write_client(args), "DELETE", f"/api/orgs/{org}/tokens/{_segment(args.id)}")
    return _done(f"Revoked token {args.id}.")


def run_publishers_list(args: argparse.Namespace) -> int:
    publishers = _call(_read_client(args), "GET", f"/api/orgs/{_org(args.org)}/publishers").get("publishers", [])
    rows = [(p["id"], f"{p['owner']}/{p.get('repository') or '*'}", p["workflow_ref"], p["ref"], p.get("holder")) for p in publishers]
    _emit(args, ("id", "repository", "workflow", "ref", "holder"), rows)
    return 0


def run_publishers_create(args: argparse.Namespace) -> int:
    org = _org(args.org)
    body = {"repository": args.repository, "workflow": args.workflow, "branch": args.branch}
    _call(_write_client(args), "POST", f"/api/orgs/{org}/publishers", body)
    return _done(f"GitHub Actions in {args.repository} can now write to {org}'s datasets.")


def run_publishers_delete(args: argparse.Namespace) -> int:
    org = _org(args.org)
    if not manage._confirm(f"Remove publisher {args.id} of {org}?", args.yes):
        print("Nothing was changed.", file=sys.stderr)
        return 1
    _call(_write_client(args), "DELETE", f"/api/orgs/{org}/publishers/{_segment(args.id)}")
    return _done(f"Removed publisher {args.id}.")


_HANDLERS = {
    ("list", None): run_list,
    ("view", None): run_view,
    ("edit", None): run_edit,
    ("members", "list"): run_members_list,
    ("members", "edit"): run_members_edit,
    ("members", "remove"): run_members_remove,
    ("invitations", "list"): run_invitations_list,
    ("invitations", "create"): run_invitations_create,
    ("invitations", "delete"): run_invitations_delete,
    ("invitations", "accept"): run_invitations_accept,
    ("teams", "list"): run_teams_list,
    ("teams", "create"): run_teams_create,
    ("teams", "delete"): run_teams_delete,
    ("teams", "add"): run_team_members_add,
    ("teams", "edit"): run_team_members_edit,
    ("teams", "remove"): run_team_members_remove,
    ("tokens", "list"): run_tokens_list,
    ("tokens", "delete"): run_tokens_delete,
    ("publishers", "list"): run_publishers_list,
    ("publishers", "create"): run_publishers_create,
    ("publishers", "delete"): run_publishers_delete,
}


def _missing_scope_hint(args: argparse.Namespace) -> str:
    _, source = auth.resolve_token(getattr(args, "token", None))
    if source == "flag":
        return " --token was given, so the saved admin token was not used."
    if source == "env":
        return f" {auth.ENV_VAR} is set, so the saved admin token was not used; unset it."
    _, expires = auth.admin_token()
    if expires is not None:
        return f" The saved admin token expired at {expires.isoformat(timespec='minutes')}."
    return ""


def run(args: argparse.Namespace) -> int:
    key = (args.org_command, getattr(args, "org_sub", None))
    try:
        return _HANDLERS[key](args)
    except api.ApiError as exc:
        hint = _missing_scope_hint(args) if str(exc) == _MISSING_SCOPE else ""
        print(f"error: {exc}{hint}", file=sys.stderr)
        return 1


def _yes(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--yes", "-y", action="store_true", help="do not ask for confirmation")


def add_parser(sub: Any) -> None:
    from queria.cli import _add_output_args

    p_org = sub.add_parser(
        "org",
        help="manage your organizations: members, invitations, teams and tokens",
        description=(
            "Reading works with your usual token. Changes need the organization "
            f"admin token, which lasts 1 hour: run `{REFRESH}` first. Issuing "
            "organization tokens stays in the browser, since it shows a secret."
        ),
    )
    org_sub = p_org.add_subparsers(dest="org_command", required=True)

    def org_arg(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("org", help="the organization's handle")

    p = org_sub.add_parser("list", help="list your organizations and your role in each")
    _add_output_args(p)
    p = org_sub.add_parser("view", help="show an organization's profile")
    org_arg(p)
    _add_output_args(p)
    p = org_sub.add_parser("edit", help="change an organization's profile (admins)")
    org_arg(p)
    p.add_argument("--name", help="display name")
    p.add_argument("--description", help="description (empty to clear)")
    p.add_argument("--homepage", help="homepage URL (empty to clear)")

    def group(name: str, help_text: str) -> Any:
        parser = org_sub.add_parser(name, help=help_text)
        return parser.add_subparsers(dest="org_sub", required=True)

    members = group("members", "list members, change their role or remove them")
    p = members.add_parser("list", help="list the members and their roles")
    org_arg(p)
    _add_output_args(p)
    p = members.add_parser("edit", help="change a member's role (admins)")
    org_arg(p)
    p.add_argument("member", help="the member's handle")
    p.add_argument("--role", choices=("admin", "member"), required=True)
    p = members.add_parser("remove", help="remove a member and revoke the tokens they issued (admins)")
    org_arg(p)
    p.add_argument("member", help="the member's handle")
    _yes(p)

    invitations = group("invitations", "invite people, revoke or accept invitations")
    p = invitations.add_parser("list", help="the organization's pending invitations, or without one, those addressed to you")
    p.add_argument("org", nargs="?", help="the organization's handle (admins)")
    _add_output_args(p)
    p = invitations.add_parser("create", help="invite someone by email (admins)")
    org_arg(p)
    p.add_argument("email")
    p.add_argument("--role", choices=("admin", "member"), default="member")
    p = invitations.add_parser("delete", help="revoke a pending invitation (admins)")
    org_arg(p)
    p.add_argument("id", help="the invitation id (`queria org invitations list <org>`)")
    _yes(p)
    p = invitations.add_parser("accept", help="accept an invitation addressed to you")
    p.add_argument("id", help="the invitation id (`queria org invitations list`)")

    teams = group("teams", "list, create or delete teams and change who is in them")
    p = teams.add_parser("list", help="list the teams and their members")
    org_arg(p)
    _add_output_args(p)
    p = teams.add_parser("create", help="create a team (admins)")
    org_arg(p)
    p.add_argument("name")
    p = teams.add_parser("delete", help="delete a team (admins)")
    org_arg(p)
    p.add_argument("team", help="the team's name or id")
    _yes(p)
    for verb, help_text in (
        ("add", "add a member to a team (admins and the team's maintainers)"),
        ("edit", "change a member's role in a team (admins)"),
        ("remove", "remove a member from a team (admins and the team's maintainers)"),
    ):
        p = teams.add_parser(verb, help=help_text)
        org_arg(p)
        p.add_argument("team", help="the team's name or id")
        p.add_argument("member", help="the member's handle")
        if verb == "add":
            p.add_argument("--role", choices=("member", "maintainer"), default="member")
        elif verb == "edit":
            p.add_argument("--role", choices=("member", "maintainer"), required=True)

    tokens = group("tokens", "list or revoke the organization's tokens (admins)")
    p = tokens.add_parser("list", help="list the organization's tokens (not their values)")
    org_arg(p)
    _add_output_args(p)
    p = tokens.add_parser("delete", help="revoke an organization token")
    org_arg(p)
    p.add_argument("id", help="the token id (`queria org tokens list <org>`)")
    _yes(p)

    publishers = group("publishers", "GitHub Actions workflows that can write to the organization's datasets (admins)")
    p = publishers.add_parser("list", help="list the registered workflows")
    org_arg(p)
    _add_output_args(p)
    p = publishers.add_parser("create", help="let a GitHub Actions workflow write")
    org_arg(p)
    p.add_argument("repository", help="owner/repo")
    p.add_argument("--workflow", required=True, help="the workflow file, e.g. sync.yml")
    p.add_argument("--branch", required=True, help="the branch it runs on, e.g. main")
    p = publishers.add_parser("delete", help="remove a registered workflow")
    org_arg(p)
    p.add_argument("id", help="the publisher id (`queria org publishers list <org>`)")
    _yes(p)
