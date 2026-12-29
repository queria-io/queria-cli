from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from queria import lint
from queria.cli import main

ELEMENTS = """name,title,entity
city_code,市区町村コード,
school_code,学校コード,jp.school
postal_code,郵便番号,jp.postal_code
"""

ENTITIES = """
- name: jp.city
  former_names: [city]
  title: { ja: 市区町村, en: Municipality }
  aliases: [市区町村コード, municipality]
  forms: [{ digits: 5 }, { digits: 6 }]
- name: jp.school
  title: { ja: 学校, en: School }
  aliases: [学校コード]
  forms: [{ pattern: "[A-H][12][0-9]{11}" }]
- name: jp.postal_code
  title: { ja: 郵便番号, en: Postal code }
  forms: [{ digits: 7 }]
"""


@pytest.fixture
def vocabulary(tmp_path: Path) -> Path:
    root = tmp_path / "vocabulary"
    (root / "entities").mkdir(parents=True)
    (root / "data_elements.csv").write_text(ELEMENTS, encoding="utf-8")
    for name in ("jp", "au", "us", "world"):
        text = ENTITIES if name == "jp" else "[]"
        (root / "entities" / f"{name}.yml").write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def rules(vocabulary: Path) -> lint.Rules:
    return lint.vocabulary_rules(str(vocabulary))


def found(rules: lint.Rules, *columns: dict) -> list[tuple[str, str, str]]:
    return [f[1:4] for f in lint.lint_table(rules, "t", list(columns))]


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ({"name": "school_code"}, [("school_code", "no entity", "jp.school")]),
        ({"name": "main_school_code"}, [("main_school_code", "no entity", "jp.school")]),
        (
            {"name": "mcd", "title": {"ja": "市区町村コード（5 桁）"}},
            [("mcd", "no entity", "jp.city")],
        ),
        ({"name": "school_code", "entity": "jp.school"}, []),
        ({"name": "school_code", "entity": "city"}, [("school_code", "different entity", "jp.school")]),
        ({"name": "x", "entity": "jp.town_hall"}, [("x", "unknown entity", "jp.town_hall")]),
        ({"name": "successor_school_codes", "title": "移行後の学校コード"}, []),
        ({"name": "city_name", "title": "市区町村名"}, []),
    ],
)
def test_column(rules: lint.Rules, column: dict, expected: list) -> None:
    assert found(rules, column) == expected


def test_a_table_already_joined_by_another_column(rules: lint.Rules) -> None:
    marked = {"name": "local_government_code", "entity": "city"}
    assert found(rules, marked, {"name": "mcd", "title": "市区町村コード"}) == []


def test_own_rules_come_first_and_ignore(rules: lint.Rules, tmp_path: Path) -> None:
    path = tmp_path / "queria-lint.yml"
    path.write_text(
        "rules:\n  - columns: [school_code]\n    entity: city\n"
        "  - columns: [customer_id]\n    entity: shop.customer\n"
        "  - columns: [item_id]\n    entity: item\n"
        "ignore: [t.postal_*]\n",
        encoding="utf-8",
    )
    own = lint.with_own_rules(rules, path)
    columns = [{"name": n} for n in ("school_code", "customer_id", "item_id", "postal_code")]
    findings = list(lint.lint_table(own, "t", columns))
    assert [f[3] for f in findings] == ["jp.city", "shop.customer", "item"]
    # Only a name that Queria would refuse gets the note.
    assert ["<your handle>" in f[4] for f in findings] == [False, False, True]


@pytest.mark.parametrize(
    "text", ["rules: [{columns: [a]}]", "rules: [{entity: jp.city}]", "ignore: a",
             "rules: [{entity: jp.city, columns: [a], pattern: '['}]"]
)
def test_invalid_rules(rules: lint.Rules, tmp_path: Path, text: str) -> None:
    path = tmp_path / "queria-lint.yml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(lint.LintError):
        lint.with_own_rules(rules, path)


def test_entities_that_the_dataset_defines(rules: lint.Rules, tmp_path: Path) -> None:
    package = {
        "entities": [
            {
                "name": "acme.customer",
                "title": {"ja": "顧客"},
                "synonyms": {"ja": ["顧客番号"]},
                "former_names": ["acme.client"],
                "pattern": "C[0-9]{6}",
                "register": {"table": "main.customers", "column": "customer_id"},
            },
            {"name": "acme.item", "register": {"table": "main.items", "column": "id"}},
            {"name": "jp.school", "register": {"table": "main.schools", "column": "id"}},
        ],
        "fdl:definitions": {"parts": "https://example.com/parts"},
        "resources": [
            {"name": "sales", "schema": {"fields": [{"name": "buyer_customer_id"}]}},
            # Described in b.fdl.md.
            {"name": "b", "schema": {"fields": [{"name": "customer_id"}]}},
        ],
    }
    pins = {
        "fdl:definitions": {
            "parts": {"entities": ["acme.part"]},
            "removed": {"entities": ["acme.removed"]},
        }
    }
    (tmp_path / "datapackage.json").write_text(json.dumps(package), encoding="utf-8")
    (tmp_path / ".fdl").mkdir()
    (tmp_path / ".fdl/upstreams.json").write_text(json.dumps(pins), encoding="utf-8")
    (tmp_path / "a.fdl.yml").write_text(
        "table: main.a\ncolumns:\n  - {name: x, title: 顧客番号}\n"
        "  - {name: id}\n  - {name: p, entity: acme.part}\n  - {name: r, entity: acme.removed}\n",
        encoding="utf-8",
    )
    (tmp_path / "b.fdl.md").write_text(
        "---\ntable: main.b\ncolumns:\n  - {name: customer_id, entity: acme.client}\n"
        "  - {name: school_code}\n---\nA guide: [not YAML\n",
        encoding="utf-8",
    )
    (tmp_path / "s.fdl.yml").write_text("schema: main\ntitle: Main\n", encoding="utf-8")
    (tmp_path / "queria-lint.yml").write_text("ignore: [b.school_code]\n", encoding="utf-8")

    defined = lint.with_definitions(rules, tmp_path)
    assert next(r for r in defined.rules if r.entity == "acme.customer").pattern == "C[0-9]{6}"
    own = lint.with_own_rules(defined, tmp_path / "queria-lint.yml")
    assert [f[:4] for f in lint.lint(tmp_path, own)] == [
        ("main.sales", "buyer_customer_id", "no entity", "acme.customer"),
        ("main.a", "x", "no entity", "acme.customer"),
        ("main.a", "r", "unknown entity", "acme.removed"),
    ]


def test_entities_of_the_lock_file_replace_those_of_fdl_pin(
    rules: lint.Rules, tmp_path: Path
) -> None:
    definition = {"url": "https://example.com/parts/", "version": "^1.0.0"}
    lock = {"lockfileVersion": 1, "definitions": {"parts": {"entities": ["acme.part"]}}}
    pins = {"fdl:definitions": {"parts": {"entities": ["acme.before"]}}}
    files = {
        "datapackage.json": {"fdl:definitions": {"parts": definition}},
        "fdl-lock.json": lock,
        ".fdl/upstreams.json": pins,
    }
    (tmp_path / ".fdl").mkdir()
    for name, content in files.items():
        (tmp_path / name).write_text(json.dumps(content), encoding="utf-8")
    current = lint.with_definitions(rules, tmp_path).current
    assert "acme.part" in current and "acme.before" not in current
    (tmp_path / "fdl-lock.json").unlink()
    assert "acme.before" in lint.with_definitions(rules, tmp_path).current


def test_values(rules: lint.Rules) -> None:
    with duckdb.connect() as con:
        con.execute("ATTACH ':memory:' AS d")
        con.execute(
            "CREATE TABLE d.main.t AS SELECT * FROM "
            "(VALUES ('1000001', 'B113211200010'), ('100-0001', NULL)) v(postal_code, school_code)"
        )
        findings = lint.lint_values(con, rules)
    assert [f[:4] for f in findings] == [
        ("main.t", "postal_code", "unexpected values", "jp.postal_code")
    ]
    assert "1 of 2" in findings[0][4]
    assert "'100-0001'" in findings[0][4]


def test_command(vocabulary: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "dataset"
    root.mkdir()
    (root / "schools.tabledoc.yml").write_text("columns:\n  - name: school_code\n")
    args = ["dataset", "lint", str(root), "--vocabulary", str(vocabulary), "--format", "csv"]
    with pytest.raises(SystemExit) as done:
        main(args)
    assert done.value.code == 0
    assert "schools,school_code,no entity,jp.school" in capsys.readouterr().out
    with pytest.raises(SystemExit) as done:
        main([*args, "--strict"])
    assert done.value.code == 1
