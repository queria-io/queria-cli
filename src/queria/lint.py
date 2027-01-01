"""`queria dataset lint`: check which columns of a dataset should have an entity.

An entity says what a code identifies (`jp.city`, `jp.school`), so that tables which
share it can be joined. The rules come from Queria's vocabulary, from the entities that
the dataset defines and from its own rules file.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

from queria import core

VOCABULARY_URL = "https://raw.githubusercontent.com/queria-io/ontology/main"
RULES_FILE = "queria-lint.yml"
PACKAGE_FILE = "datapackage.json"
COLUMNS = ("table", "column", "problem", "entity", "detail")

_ENTITY_FILES = ("jp", "au", "us", "world")
_TIMEOUT_S = 30
# Where fdl notes the entities that other datasets define: `definitions` of the lock file
# of FDL 2.0, or `fdl:definitions` of what `fdl pin` of its alpha versions writes.
_LOCK = "fdl-lock.json"
_PINS = Path(".fdl", "upstreams.json")
_SKIPPED_FOLDERS = frozenset(("target", "dbt_packages", "node_modules", "tables"))
# Names that a register can give its codes, but that mean something else in other tables.
_GENERIC_COLUMNS = frozenset(("id", "code", "key", "number"))
_BRACKETS = re.compile(r"[（(][^（）()]*[）)]")
# English labels such as "postal code" do not say which country's code they are.
_CODE_LABEL = re.compile(r"[^\x00-\x7f].*(コード|番号|ID)$")
# `<handle>.<name>`: an account's own entity, which its datasets can publish. A handle of
# two letters cannot have one: the vocabulary uses those for countries.
_OWN_ENTITY = re.compile(r"[a-z][a-z0-9-]{2,62}\.[a-z][a-z0-9_]{0,62}")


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
    """Entities that the vocabulary does not have."""

    def ignores(self, table: str, column: str) -> bool:
        # FDL v2 writes the schema before the table.
        names = (f"{table}.{column}", f"{table.rpartition('.')[2]}.{column}")
        return any(fnmatchcase(name, pattern) for name in names for pattern in self.ignore)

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
    labels = sorted(
        (
            (label, entity["name"])
            for entity in entities
            for label in (entity["title"]["ja"], *entity.get("aliases", ()))
            if _CODE_LABEL.match(label)
        ),
        key=lambda pair: -len(pair[0]),
    )
    by_title = [
        Rule(entity, titles=(label,), pattern=patterns.get(entity)) for label, entity in labels
    ]
    return Rules((*by_name, *by_title), current)


def _json(path: Path) -> dict[str, Any]:
    """The object in the file at ``path``, or an empty one if there is no file."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LintError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise LintError(f"{path}: expected an object")
    return data


def _objects(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _texts(value: Any) -> Iterator[str]:
    """Every string in ``value``, whatever its languages."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)


def _defined_rule(path: Path, entity: dict[str, Any]) -> Rule:
    pattern = _valid_pattern(path, entity["name"], entity.get("pattern"))
    register = entity.get("register")
    column = register.get("column") if isinstance(register, dict) else None
    named = isinstance(column, str) and column not in _GENERIC_COLUMNS
    labels = (*_texts(entity.get("title")), *_texts(entity.get("synonyms")))
    return Rule(
        entity["name"],
        columns=(column, f"*_{column}") if named else (),
        titles=tuple(label for label in labels if _CODE_LABEL.match(label)),
        pattern=pattern,
    )


def with_definitions(base: Rules, root: Path) -> Rules:
    """``base`` with the entities that the dataset in ``root`` defines or takes from others."""
    path = root / PACKAGE_FILE
    package = _json(path)
    # For an entity of the vocabulary, a dataset gives only its register.
    defined = [
        entity
        for entity in _objects(package.get("entities"))
        if isinstance(entity.get("name"), str) and entity["name"] not in base.current
    ]
    names = {
        name: entity["name"]
        for entity in defined
        for name in (*_strings(path, entity, "former_names"), entity["name"])
    }
    if (root / _LOCK).is_file():
        pins = _json(root / _LOCK).get("definitions")
    else:
        pins = _json(root / _PINS).get("fdl:definitions")
    sources = package.get("fdl:definitions")
    pinned = [
        name
        for dataset in (sources if isinstance(sources, dict) else {})
        if isinstance(pins, dict) and isinstance(pins.get(dataset), dict)
        for name in _texts(pins[dataset].get("entities"))
    ]
    added = {name: name for name in pinned} | names
    return replace(
        base,
        rules=(*(_defined_rule(path, entity) for entity in defined), *base.rules),
        current=added | base.current,
        own=base.own | (added.keys() - base.current.keys()),
    )


def _valid_pattern(path: Path, entity: str, pattern: Any) -> str | None:
    try:
        re.compile(pattern or "")
    except (re.error, TypeError) as exc:
        raise LintError(f"{path}: the pattern of {entity} is not valid: {exc}") from exc
    return pattern


def _own_rule(path: Path, item: Any) -> Rule:
    if not isinstance(item, dict) or not isinstance(item.get("entity"), str):
        raise LintError(f"{path}: every rule needs an entity")
    pattern = _valid_pattern(path, item["entity"], item.get("pattern"))
    columns, titles = (_strings(path, item, key) for key in ("columns", "titles"))
    if not columns and not titles:
        raise LintError(f"{path}: the rule of {item['entity']} needs columns or titles")
    return Rule(item["entity"], columns, titles, pattern)


def _strings(path: Path, item: dict[str, Any], key: str) -> tuple[str, ...]:
    value = item.get(key) or []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise LintError(f"{path}: {key} must be a list of strings")
    return tuple(value)


def with_own_rules(base: Rules, path: Path) -> Rules:
    """``base`` with the rules of the file at ``path`` tried first."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise LintError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise LintError(f"{path}: expected `rules` and `ignore`")
    own = tuple(_own_rule(path, item) for item in data.get("rules") or [])
    added = {rule.entity for rule in own} - set(base.current)
    return Rules(
        # A rule may use a former name.
        (*(replace(r, entity=base.current.get(r.entity, r.entity)) for r in own), *base.rules),
        base.current | {name: name for name in added},
        _strings(path, data, "ignore"),
        base.own | added,
    )


def _title(value: Any) -> str:
    text = value.get("ja") or value.get("en") if isinstance(value, dict) else value
    return text if isinstance(text, str) else ""


def _description(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
        # The guide after the front matter is not YAML.
        front = text.split("\n---", 1)[0] if path.suffix == ".md" else text
        data = yaml.safe_load(front)
    except (OSError, yaml.YAMLError) as exc:
        raise LintError(f"Cannot read {path}: {exc}") from exc
    return data if isinstance(data, dict) else {}


def _columns(value: Any) -> list[dict[str, Any]]:
    return [c for c in _objects(value) if isinstance(c.get("name"), str)]


def _qualified(table: str) -> str:
    return table if "." in table else f"main.{table}"


def _packaged_tables(package: dict[str, Any]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """The tables that FDL v2 lists in datapackage.json, which can describe their columns too."""
    for table in _objects(package.get("resources")):
        schema = table.get("schema")
        if isinstance(table.get("name"), str) and isinstance(schema, dict):
            yield _qualified(table["name"]), _columns(schema.get("fields"))


def described_tables(root: Path) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """Each described table under ``root`` and its columns."""
    # FDL v2 can describe one table in several places.
    tables: dict[str, dict[str, dict[str, Any]]] = {}

    def add(table: str, columns: list[dict[str, Any]]) -> None:
        merged = tables.setdefault(table, {})
        for column in columns:
            merged[column["name"]] = merged.get(column["name"], {}) | column

    for table, columns in _packaged_tables(_json(root / PACKAGE_FILE)):
        add(table, columns)
    for path in sorted(root.rglob("*")):
        if not path.name.endswith((".tabledoc.yml", ".fdl.yml", ".fdl.md")):
            continue
        folders = path.relative_to(root).parts
        if any(part.startswith(".") or part in _SKIPPED_FOLDERS for part in folders):
            continue
        data = _description(path)
        columns = _columns(data.get("columns"))
        if path.name.endswith(".tabledoc.yml"):
            yield path.name.removesuffix(".tabledoc.yml"), columns
        # A file without a table describes a schema.
        elif isinstance(data.get("table"), str):
            add(_qualified(data["table"]), columns)
    for table, merged in tables.items():
        yield table, list(merged.values())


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
            refused = rule.entity in rules.own and not _OWN_ENTITY.fullmatch(rule.entity)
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
    import duckdb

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
        rules = with_definitions(vocabulary_rules(args.vocabulary), root)
        if args.rules or own.is_file():
            rules = with_own_rules(rules, own)
        findings = lint(root, rules) + (_values(args.ducklake, rules) if args.ducklake else [])
    except LintError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if findings or args.format:
        _emit_rows(COLUMNS, findings, args.format, None)
    if not args.ducklake and not any(True for _ in described_tables(root)):
        print(f"No table descriptions found under {root.resolve()}", file=sys.stderr)
    print(f"{len(findings)} finding(s)", file=sys.stderr)
    return 1 if findings and args.strict else 0


def add_parser(dataset_sub: Any) -> None:
    p = dataset_sub.add_parser(
        "lint",
        help="find code columns without the entity that joins them to other datasets",
        description=(
            "Reads the *.tabledoc.yml, *.fdl.yml and *.fdl.md files under a folder and lists "
            "the columns that look like a code but have no entity, or have a different one. "
            f"The rules come from Queria's vocabulary, from `entities` in {PACKAGE_FILE} and "
            f"from {RULES_FILE} in that folder."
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
