"""`queria dataset lint`: check which columns of a dataset should have an entity.

An entity says what a code identifies (`jp.city`, `jp.school`), so that tables which
share it can be joined. The rules come from Queria's vocabulary and from the dataset's
own rules file.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import duckdb
import yaml

from queria import auth, catalog, core
from queria.vocabulary import DATASET, OWN_ENTITY

VOCABULARY_URL = "https://raw.githubusercontent.com/queria-io/vocabulary/main"
RULES_FILE = "queria-lint.yml"
COLUMNS = ("table", "column", "problem", "entity", "detail")

_ENTITY_FILES = ("jp", "au", "us", "world")
_TIMEOUT_S = 30
_BRACKETS = re.compile(r"[（(][^（）()]*[）)]")
# English labels such as "postal code" do not say which country's code they are.
_CODE_LABEL = re.compile(r"[^\x00-\x7f].*(コード|番号|ID)$")


class LintError(RuntimeError):
    """The rules or the description could not be read."""


@dataclass(frozen=True)
class Rule:
    """Columns with one of these names, or titles ending so, identify ``entity``."""

    entity: str
    columns: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()
    pattern: str | None = None

    def names(self, column: str) -> bool:
        return any(fnmatchcase(column, name) for name in self.columns)

    def matches(self, column: str, title: str) -> bool:
        # A list of codes does not join as it is.
        if column.endswith(("_codes", "_ids", "_numbers")):
            return self.names(column)
        base = _BRACKETS.sub("", title).strip()
        return self.names(column) or any(base.endswith(label) for label in self.titles)


@dataclass(frozen=True)
class Rules:
    rules: tuple[Rule, ...]
    current: dict[str, str]
    """The entity's name now, by its name now and its former names."""
    ignore: tuple[str, ...] = ()
    own: frozenset[str] = frozenset()
    """Entities that only the dataset's rules file has."""

    def ignores(self, table: str, column: str) -> bool:
        return any(fnmatchcase(f"{table}.{column}", name) for name in self.ignore)

    def find(self, column: str, title: str) -> Rule | None:
        return next((r for r in self.rules if r.matches(column, title)), None)


Finding = tuple[str, str, str, str, str]


def _read(root: str, name: str) -> str:
    if "://" not in root:
        return Path(root, name).read_text(encoding="utf-8")
    request = urllib.request.Request(
        f"{root.rstrip('/')}/{name}", headers={"User-Agent": f"queria/{core.version()}"}
    )
    with urllib.request.urlopen(request, timeout=_TIMEOUT_S) as response:
        return response.read().decode("utf-8")


def _pattern(forms: Iterable[dict[str, Any]]) -> str | None:
    """One expression for every form an entity's code is written in."""
    parts = [
        form.get("pattern")
        or (f"[0-9]{{{form['digits']}}}" if "digits" in form else None)
        or (f"[A-Z]{{{form['letters']}}}" if "letters" in form else None)
        for form in forms
    ]
    return "|".join(f"(?:{p})" for p in parts) if parts and all(parts) else None


def vocabulary_rules(root: str) -> Rules:
    """The rules of the vocabulary at ``root``, a folder or a URL."""
    try:
        entities = [
            entity
            for name in _ENTITY_FILES
            for entity in yaml.safe_load(_read(root, f"entities/{name}.yml"))
        ]
        elements = list(csv.DictReader(_read(root, "data_elements.csv").splitlines()))
    except (OSError, urllib.error.URLError, yaml.YAMLError) as exc:
        raise LintError(f"Cannot read the vocabulary at {root}: {exc}") from exc

    current = {
        name: entity["name"]
        for entity in entities
        for name in (entity["name"], *entity.get("former_names", ()))
    }
    patterns = {e["name"]: _pattern(e.get("forms", ())) for e in entities}
    by_name = [
        Rule(entity, columns=(row["name"], f"*_{row['name']}"), pattern=patterns.get(entity))
        for row in elements
        if (entity := current.get(row["entity"]))
    ]
    labels = [
        (label, entity["name"])
        for entity in entities
        for label in (entity["title"]["ja"], *entity.get("aliases", ()))
    ]
    return Rules((*by_name, *_title_rules(labels, patterns)), current)


def _title_rules(
    labels: Iterable[tuple[str, str]], patterns: dict[str, str | None]
) -> tuple[Rule, ...]:
    """A rule for every label that names a code, the longest first."""
    named = sorted(
        (pair for pair in labels if _CODE_LABEL.match(pair[0])), key=lambda pair: -len(pair[0])
    )
    return tuple(Rule(entity, (), (label,), patterns.get(entity)) for label, entity in named)


def with_account_vocabulary(base: Rules, con: core.Connection, handle: str) -> Rules:
    """``base`` with the entities that ``handle`` published by `queria vocabulary push`."""
    try:
        con.attach(f"{handle}/{DATASET}", alias="own")
        entities = con.sql("SELECT name, former_names, title, aliases FROM own.terms.entities")
        forms = con.sql("SELECT entity, digits, letters, pattern FROM own.terms.entity_forms")
        columns = con.sql(
            "SELECT entity, list(column_name) FROM own.terms.entity_columns GROUP BY ALL ORDER BY 1"
        )
        named, formed, listed = (r.fetchall() for r in (entities, forms, columns))
    except (duckdb.Error, core.NoSuchDatasetError, catalog.CatalogError, ValueError) as exc:
        raise LintError(f"Cannot read {handle}/{DATASET}: {exc}") from exc
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for entity, *form in formed:
        by_entity.setdefault(entity, []).append(
            {k: v for k, v in zip(("digits", "letters", "pattern"), form, strict=True) if v}
        )
    own = {name: _pattern(by_entity.get(name, ())) for name, *_ in named}
    patterns = {r.entity: r.pattern for r in base.rules} | own
    by_name = [
        Rule(entity, tuple(names), (), patterns.get(entity))
        for entity, names in ((base.current.get(e, e), names) for e, names in listed)
    ]
    labels = [(label, name) for name, _, title, aliases in named for label in (title, *aliases)]
    return Rules(
        (*by_name, *_title_rules(labels, own), *base.rules),
        base.current | {n: name for name, former, *_ in named for n in (name, *former)},
        base.ignore,
        base.own,
    )


def _own_rule(path: Path, item: Any) -> Rule:
    if not isinstance(item, dict) or not isinstance(item.get("entity"), str):
        raise LintError(f"{path}: every rule needs an entity")
    pattern = item.get("pattern")
    try:
        re.compile(pattern or "")
    except (re.error, TypeError) as exc:
        raise LintError(f"{path}: the pattern of {item['entity']} is not valid: {exc}") from exc
    columns, titles = (_strings(path, item, key) for key in ("columns", "titles"))
    if not columns and not titles:
        raise LintError(f"{path}: the rule of {item['entity']} needs columns or titles")
    return Rule(item["entity"], columns, titles, pattern)


def _strings(path: Path, item: dict[str, Any], key: str) -> tuple[str, ...]:
    value = item.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise LintError(f"{path}: {key} must be a list of strings")
    return tuple(value)


def read_rules_file(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise LintError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("vocabulary"), str | None):
        raise LintError(f"{path}: expected `vocabulary`, `rules` and `ignore`")
    return data


def with_own_rules(base: Rules, path: Path, data: dict[str, Any]) -> Rules:
    """``base`` with the rules in ``data``, read from ``path``, tried first."""
    own = tuple(_own_rule(path, item) for item in data.get("rules") or [])
    added = {rule.entity for rule in own} - set(base.current)
    return Rules(
        # A rule may use a former name.
        (*(replace(r, entity=base.current.get(r.entity, r.entity)) for r in own), *base.rules),
        base.current | {name: name for name in added},
        _strings(path, data, "ignore"),
        frozenset(added),
    )


def _title(value: Any) -> str:
    text = value.get("ja") or value.get("en") if isinstance(value, dict) else value
    return text if isinstance(text, str) else ""


def described_tables(root: Path) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Each described table under ``root`` and its columns."""
    for path in sorted(root.rglob("*.tabledoc.yml")):
        if any(part.startswith(".") or part == "target" for part in path.relative_to(root).parts):
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise LintError(f"Cannot read {path}: {exc}") from exc
        columns = data.get("columns") if isinstance(data, dict) else None
        yield (
            path.name.removesuffix(".tabledoc.yml"),
            [c for c in columns or [] if isinstance(c, dict) and isinstance(c.get("name"), str)],
        )


def lint_table(rules: Rules, table: str, columns: list[dict[str, Any]]) -> Iterator[Finding]:
    marked = {rules.current.get(e, e) for c in columns if (e := c.get("entity"))}
    for column in columns:
        name, entity = column["name"], column.get("entity")
        if rules.ignores(table, name):
            continue
        rule = rules.find(name, _title(column.get("title")))
        if entity and entity not in rules.current:
            yield table, name, "unknown entity", entity, "no rule or vocabulary has this name"
        elif rule and entity and rules.current[entity] != rule.entity:
            yield table, name, "different entity", rule.entity, f"the description has {entity}"
        # Another column with the entity already joins the table.
        elif rule and not entity and rule.entity not in marked:
            refused = rule.entity in rules.own and not OWN_ENTITY.fullmatch(rule.entity)
            note = ". To publish it to Queria, name it `<your handle>.<name>`" if refused else ""
            yield (
                table,
                name,
                "no entity",
                rule.entity,
                f"add `entity: {rule.entity}`{note}",
            )


def lint(root: Path, rules: Rules) -> list[Finding]:
    return [
        finding
        for table, columns in described_tables(root)
        for finding in lint_table(rules, table, columns)
    ]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def lint_values(con: Any, rules: Rules) -> list[Finding]:
    """Columns of the attached catalog ``d`` whose values do not have the form of their code."""
    columns = con.execute(
        "SELECT schema_name, table_name, column_name FROM duckdb_columns() "
        "WHERE database_name = 'd' AND data_type = 'VARCHAR' ORDER BY ALL"
    ).fetchall()
    named = [
        (schema, table, column, rule)
        for schema, table, column in columns
        if not schema.startswith("_") and not rules.ignores(table, column)
        if (rule := next((r for r in rules.rules if r.names(column)), None)) and rule.pattern
    ]
    return [
        (
            f"{schema}.{table}",
            column,
            "unexpected values",
            rule.entity,
            f"{bad} of {total} values do not match {rule.pattern}, such as {example!r}",
        )
        for schema, table, column, rule in named
        for total, bad, example in con.execute(
            f"SELECT count(v), count(v) FILTER (NOT ok), any_value(v) FILTER (NOT ok) FROM "
            f"(SELECT {_quoted(column)} AS v, regexp_full_match({_quoted(column)}, ?) AS ok "
            f"FROM d.{_quoted(schema)}.{_quoted(table)})",
            [rule.pattern],
        ).fetchall()
        if bad
    ]


def _values(working: str, rules: Rules) -> list[Finding]:
    if not Path(working).is_file():
        raise LintError(f"No working metadata at {working}")
    source = working.replace("'", "''")
    kind = "" if working.endswith(".ducklake") else "sqlite:"
    try:
        with duckdb.connect() as con:
            con.execute(f"ATTACH 'ducklake:{kind}{source}' AS d (READ_ONLY)")
            return lint_values(con, rules)
    except duckdb.Error as exc:
        raise LintError(f"Cannot read the values in {working}: {exc}") from exc


def run(args: argparse.Namespace) -> int:
    from queria.cli import _emit_rows

    root = Path(args.path)
    own = Path(args.rules) if args.rules else root / RULES_FILE
    try:
        if not root.is_dir():
            raise LintError(f"No folder at {root}")
        rules = vocabulary_rules(args.vocabulary)
        if args.rules or own.is_file():
            data = read_rules_file(own)
            if handle := data.get("vocabulary"):
                token, _ = auth.resolve_token(getattr(args, "token", None))
                storage = getattr(args, "storage", core.DEFAULT_STORAGE)
                rules = with_account_vocabulary(rules, core.connect(storage, token=token), handle)
            rules = with_own_rules(rules, own, data)
        findings = lint(root, rules) + (_values(args.ducklake, rules) if args.ducklake else [])
    except LintError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if findings or args.format:
        _emit_rows(COLUMNS, findings, args.format, None)
    print(f"{len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings and args.strict else 0


def add_parser(dataset_sub: Any) -> None:
    p = dataset_sub.add_parser(
        "lint",
        help="find code columns without the entity that joins them to other datasets",
        description=(
            "Reads the *.tabledoc.yml files under a folder and lists the columns that look "
            "like a code but have no entity, or have a different one. The rules come from "
            f"Queria's vocabulary and from {RULES_FILE} in that folder."
        ),
    )
    p.add_argument("path", nargs="?", default=".", help="the dataset's folder (default: here)")
    p.add_argument("--rules", metavar="FILE", help=f"your own rules (default: {RULES_FILE})")
    p.add_argument(
        "--ducklake",
        metavar="WORKING",
        help="also check the values in this working metadata, such as .fdl/work.sqlite",
    )
    p.add_argument(
        "--vocabulary",
        metavar="DIR|URL",
        default=VOCABULARY_URL,
        help="the vocabulary to read the shared rules from",
    )
    p.add_argument("--strict", action="store_true", help="exit with 1 when there are findings")
    p.add_argument("--format", choices=("table", "json", "csv", "markdown"), help="output format")
