"""`queria vocabulary push`: an account's own entities, kept in its dataset `vocabulary`.

The tables have the columns of Queria's shared vocabulary (`queria/vocabulary`), and
`entity_columns` adds the column names that should have each entity.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import sys
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import duckdb
import yaml

from queria import api, manage

DATASET = "vocabulary"
DEFAULT_FILE = "entities.yml"
# `<handle>.<name>`: an account's own entity, which its datasets can publish. A handle of
# two letters cannot have one: the shared vocabulary uses those for countries.
OWN_ENTITY = re.compile(r"[a-z][a-z0-9-]{2,62}\.[a-z][a-z0-9_]{0,62}")

TABLES = {
    "entities": {
        "name": "VARCHAR",
        "former_names": "VARCHAR[]",
        "kind": "VARCHAR",
        "level": "INTEGER",
        "title": "VARCHAR",
        "title_en": "VARCHAR",
        "description": "VARCHAR",
        "description_en": "VARCHAR",
        "aliases": "VARCHAR[]",
        "url": "VARCHAR",
    },
    "entity_forms": {
        "entity": "VARCHAR",
        "position": "INTEGER",
        "title": "VARCHAR",
        "title_en": "VARCHAR",
        "digits": "INTEGER",
        "letters": "INTEGER",
        "pattern": "VARCHAR",
        "starts_with_digits": "INTEGER",
    },
    "entity_columns": {"entity": "VARCHAR", "column_name": "VARCHAR"},
}
_KEYS = {
    "name", "former_names", "title", "description", "aliases", "url", "columns", "forms",
}  # fmt: skip
_FORM_KEYS = {"title", "digits", "letters", "pattern", "starts_with"}

Rows = dict[str, list[tuple[Any, ...]]]


class VocabularyError(RuntimeError):
    """The vocabulary could not be read or published."""


def _strings(where: str, item: dict[str, Any], key: str) -> list[str]:
    value = item.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise VocabularyError(f"{where}: {key} must be a list of strings")
    return value


def _text(where: str, item: dict[str, Any], key: str) -> tuple[str | None, str | None]:
    """A text in Japanese and English. A plain string is the Japanese one."""
    value = item.get(key)
    texts = value if isinstance(value, dict) else {"ja": value}
    if set(texts) - {"ja", "en"} or not all(isinstance(v, str | None) for v in texts.values()):
        raise VocabularyError(f"{where}: {key} must be a string or {{ ja: ..., en: ... }}")
    return texts.get("ja"), texts.get("en")


def _known(where: str, item: dict[str, Any], keys: set[str]) -> None:
    if unknown := sorted(str(key) for key in set(item) - keys):
        raise VocabularyError(f"{where}: unknown {', '.join(unknown)}")


def _form(where: str, position: int, form: Any) -> tuple[Any, ...]:
    if not isinstance(form, dict):
        raise VocabularyError(f"{where}: every form must have digits, letters or pattern")
    _known(where, form, _FORM_KEYS)
    if sum(key in form for key in ("digits", "letters", "pattern")) != 1:
        raise VocabularyError(f"{where}: a form has one of digits, letters and pattern")
    numbers = [form.get(key) for key in ("digits", "letters", "starts_with")]
    if not all(n is None or (type(n) is int and n > 0) for n in numbers):
        raise VocabularyError(f"{where}: digits, letters and starts_with are whole numbers")
    pattern = form.get("pattern")
    try:
        re.compile("" if pattern is None else pattern)
    except (re.error, TypeError) as exc:
        raise VocabularyError(f"{where}: the pattern is not valid: {exc}") from exc
    digits, letters, starts_with = numbers
    return position, *_text(where, form, "title"), digits, letters, pattern, starts_with


def _entity(where: str, item: Any) -> Rows:
    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        raise VocabularyError(f"{where}: every entity needs a name")
    name = item["name"]
    where = f"{where}: {name}"
    columns = [(name, column) for column in _strings(where, item, "columns")]
    if not OWN_ENTITY.fullmatch(name):
        # An entity of the shared vocabulary: its meaning is defined there.
        if set(item) != {"name", "columns"} or not columns:
            raise VocabularyError(
                f"{where}: name your own entity `<your handle>.<name>`, with a handle of 3 or "
                "more letters. An entity of the shared vocabulary takes only `columns`"
            )
        return {"entity_columns": columns}
    _known(where, item, _KEYS)
    title, title_en = _text(where, item, "title")
    if not title and not title_en:
        raise VocabularyError(f"{where}: needs a title")
    forms = item.get("forms") or []
    if not isinstance(forms, list):
        raise VocabularyError(f"{where}: forms must be a list")
    url = item.get("url")
    if not isinstance(url, str | None):
        raise VocabularyError(f"{where}: url must be a string")
    return {
        "entities": [
            (
                name,
                _strings(where, item, "former_names"),
                None,
                None,
                title or title_en,
                title_en,
                *_text(where, item, "description"),
                _strings(where, item, "aliases"),
                url,
            )
        ],
        "entity_forms": [(name, *_form(where, i, form)) for i, form in enumerate(forms, 1)],
        "entity_columns": columns,
    }


def read(path: Path) -> Rows:
    """The rows of the vocabulary's tables, from the YAML file at ``path``."""
    try:
        items = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise VocabularyError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(items, list) or not items:
        raise VocabularyError(f"{path}: expected a list of entities")
    parts = [_entity(str(path), item) for item in items]
    rows = {table: [row for part in parts for row in part.get(table, [])] for table in TABLES}
    names = [n for row in rows["entities"] for n in (row[0], *row[1])]
    if repeated := sorted({n for n in names if names.count(n) > 1}):
        raise VocabularyError(f"{path}: more than one entity is named {', '.join(repeated)}")
    # Two entities for one column name would leave the linter to pick one.
    claimed = [column for _, column in rows["entity_columns"]]
    if repeated := sorted({c for c in claimed if claimed.count(c) > 1}):
        raise VocabularyError(f"{path}: more than one entity has the column {', '.join(repeated)}")
    return rows


def owner_of(rows: Rows, given: str | None) -> str:
    """The account the vocabulary belongs to: the handle its own entities start with."""
    handles = {row[0].partition(".")[0] for row in rows["entities"]} | ({given} if given else set())
    if len(handles) > 1:
        raise VocabularyError(
            f"one vocabulary belongs to one account, not {', '.join(sorted(handles))}"
        )
    if not handles:
        raise VocabularyError("say whose vocabulary it is with --owner")
    return handles.pop()


def _fdl(*args: str) -> str:
    """Run an fdl command and return what it printed. fdl explains a failure itself."""
    from fdl.cli import app

    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            app(args=list(args), prog_name="fdl")
    except SystemExit as exc:
        if exc.code:
            raise VocabularyError(f"`fdl {args[0]}` failed") from exc
    return out.getvalue()


@contextlib.contextmanager
def _opened(working: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    from fdl import catalog

    data = catalog.working_data_path(working)
    with duckdb.connect() as con:
        for statement in filter(None, catalog.attach_sql(working, alias="d", data_path=data)):
            con.execute(statement)
        yield con


def _current(con: duckdb.DuckDBPyConnection, table: str) -> list[tuple[Any, ...]] | None:
    try:
        return con.execute(f"SELECT {', '.join(TABLES[table])} FROM d.terms.{table}").fetchall()
    except (duckdb.CatalogException, duckdb.BinderException):
        return None


def _same(ours: Iterable[tuple[Any, ...]], theirs: Iterable[tuple[Any, ...]] | None) -> bool:
    return theirs is not None and sorted(map(repr, ours)) == sorted(map(repr, theirs))


def write(con: duckdb.DuckDBPyConnection, rows: Rows) -> list[str]:
    """Replace the tables that differ from ``rows`` in the catalog ``d``, and return them."""
    others = con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE database_name = 'd' "
        "AND schema_name = 'terms' AND NOT list_contains(?, table_name) ORDER BY 1",
        [list(TABLES)],
    ).fetchall()
    if others:
        raise VocabularyError(
            f"the dataset has other tables in `terms` ({', '.join(t for (t,) in others)}), "
            "so it was not made by this command"
        )
    changed = [table for table in TABLES if not _same(rows[table], _current(con, table))]
    con.execute("CREATE SCHEMA IF NOT EXISTS d.terms")
    for table in changed:
        columns = TABLES[table]
        con.execute(
            f"CREATE OR REPLACE TABLE d.terms.{table} "
            f"({', '.join(f'{name} {kind}' for name, kind in columns.items())})"
        )
        if rows[table]:
            marks = f"({', '.join('?' for _ in columns)})"
            con.execute(
                f"INSERT INTO d.terms.{table} VALUES {', '.join(marks for _ in rows[table])}",
                [value for row in rows[table] for value in row],
            )
    return changed


def publish(remote: str, rows: Rows, *, author: str, message: str) -> list[str]:
    """Publish ``rows`` to the dataset at ``remote``. Returns the tables that changed."""
    with tempfile.TemporaryDirectory(prefix="queria-vocabulary-") as folder:
        working = Path(folder, f"{DATASET}.sqlite")
        _fdl("clone", remote, str(working))
        with _opened(working) as con:
            changed = write(con, rows)
        if changed:
            _fdl("commit", str(working), "-m", message, "--author", author)
            _fdl("push", str(working))
        return changed


def push(args: argparse.Namespace) -> str:
    rows = read(Path(args.file))
    owner = owner_of(rows, args.owner)
    client = manage._client(args)
    found = next((d for d in client.list_datasets(owner) if d.name == DATASET), None)
    dataset = found or client.create_dataset(DATASET, owner=owner)
    if found is None:
        print(f"Created {dataset.slug} ({dataset.visibility}).", file=sys.stderr)
    changed = publish(
        manage.remote_url(args, dataset) + "/", rows, author=owner, message=args.message
    )
    count = len(rows["entities"])
    if not changed:
        return f"{dataset.slug} already has these {count} entities. Nothing was published."
    return f"Published {count} entities to {dataset.slug} ({dataset.visibility})."


def run(args: argparse.Namespace) -> int:
    try:
        print(push(args))
    except (VocabularyError, manage.CommandError, api.ApiError, duckdb.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def add_parser(sub: Any) -> None:
    p_vocabulary = sub.add_parser(
        "vocabulary", help="publish the meaning of your own entities, such as acme.customer"
    )
    vocabulary_sub = p_vocabulary.add_subparsers(dest="vocabulary_command", required=True)
    p = vocabulary_sub.add_parser(
        "push",
        help="publish a YAML file of entities to your dataset `vocabulary`",
        description=(
            "Checks the file and publishes it as the dataset <handle>/vocabulary, which is "
            "created as a private one when you have none. `queria dataset lint` reads it in the "
            "repositories whose queria-lint.yml has `vocabulary: <handle>`."
        ),
    )
    p.add_argument(
        "file", nargs="?", default=DEFAULT_FILE, help=f"the entities (default: {DEFAULT_FILE})"
    )
    p.add_argument(
        "--owner",
        help="the account it belongs to (default: the handle your entities start with)",
    )
    p.add_argument(
        "--message", "-m", default="Update the vocabulary", help="what changed, for the history"
    )
