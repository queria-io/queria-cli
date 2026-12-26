from __future__ import annotations

from pathlib import Path

import pytest

from queria import core, lint, vocabulary
from queria.cli import main

ENTITIES = """
- name: acme.customer
  former_names: [acme.client]
  title: { ja: 顧客, en: Customer }
  description: 顧客管理システムが付ける番号
  aliases: [顧客番号]
  columns: [customer_id, "*_customer_id"]
  forms:
    - pattern: "C[0-9]{6}"
      title: { ja: C と 6 桁の数字 }
- name: acme.product
  title: 商品
- name: city
  columns: [mcd]
"""


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "entities.yml"
    path.write_text(ENTITIES, encoding="utf-8")
    return path


@pytest.fixture
def remote(tmp_path: Path) -> str:
    folder = tmp_path / "remote" / "vocabulary"
    vocabulary._fdl("init", str(folder))
    return str(folder)


def read_text(tmp_path: Path, text: str) -> vocabulary.Rows:
    path = tmp_path / "e.yml"
    path.write_text(text, encoding="utf-8")
    return vocabulary.read(path)


def published(remote: str, tmp_path: Path, sql: str) -> list[tuple]:
    working = tmp_path / "read.sqlite"
    vocabulary._fdl("clone", remote, str(working))
    with vocabulary._opened(working) as con:
        return con.execute(sql).fetchall()


def test_publish(source: Path, remote: str, tmp_path: Path) -> None:
    rows = vocabulary.read(source)
    assert vocabulary.owner_of(rows, None) == "acme"
    assert vocabulary.publish(remote, rows, author="acme", message="m") == list(vocabulary.TABLES)
    assert published(
        remote, tmp_path, "SELECT name, former_names, title, title_en, aliases FROM d.terms.entities"
    ) == [
        ("acme.customer", ["acme.client"], "顧客", "Customer", ["顧客番号"]),
        ("acme.product", [], "商品", None, []),
    ]


def test_publish_again(source: Path, remote: str) -> None:
    rows = vocabulary.read(source)
    vocabulary.publish(remote, rows, author="acme", message="m")
    assert vocabulary.publish(remote, rows, author="acme", message="m") == []
    fewer = rows | {"entity_forms": []}
    assert vocabulary.publish(remote, fewer, author="acme", message="m") == ["entity_forms"]


def test_other_tables_are_not_replaced(source: Path, remote: str, tmp_path: Path) -> None:
    working = tmp_path / "w.sqlite"
    vocabulary._fdl("clone", remote, str(working))
    with vocabulary._opened(working) as con:
        con.execute("CREATE SCHEMA d.terms")
        con.execute("CREATE TABLE d.terms.kinds AS SELECT 1 AS a")
        with pytest.raises(vocabulary.VocabularyError, match="kinds"):
            vocabulary.write(con, vocabulary.read(source))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("name: acme.a", "a list"),
        ("- title: a", "needs a name"),
        ("- name: jp.customer\n  title: a", "3 or more letters"),
        ("- name: customer\n  title: a\n  columns: [a]", "your handle"),
        ("- name: acme.a", "needs a title"),
        ("- name: acme.a\n  title: a\n  kind: x", "unknown kind"),
        ("- name: acme.a\n  title: a\n  forms: [{digits: 3, pattern: a}]", "one of digits"),
        ("- name: acme.a\n  title: a\n  forms: [{digits: '3'}]", "whole numbers"),
        ("- name: acme.a\n  title: a\n  forms: [{pattern: '['}]", "not valid"),
        ("- {name: acme.a, title: a}\n- {name: acme.b, title: b, former_names: [acme.a]}", "acme.a"),
        ("- {name: acme.a, title: a, columns: [x]}\n- {name: jp.city, columns: [x]}", "column x"),
    ],
)
def test_refused(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(vocabulary.VocabularyError, match=message):
        read_text(tmp_path, text)


def test_owner(tmp_path: Path) -> None:
    shared = read_text(tmp_path, "- {name: jp.city, columns: [mcd]}")
    assert vocabulary.owner_of(shared, "acme") == "acme"
    with pytest.raises(vocabulary.VocabularyError, match="--owner"):
        vocabulary.owner_of(shared, None)
    two = read_text(tmp_path, "- {name: acme.a, title: a}\n- {name: shop.a, title: a}")
    with pytest.raises(vocabulary.VocabularyError, match="acme, shop"):
        vocabulary.owner_of(two, None)


def test_command_creates_the_dataset(
    source: Path, queria_api, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent = []
    monkeypatch.setattr(
        vocabulary, "publish", lambda remote, rows, **kw: sent.append((remote, kw)) or ["entities"]
    )
    with pytest.raises(SystemExit) as done:
        main(["vocabulary", "push", str(source)])
    assert done.value.code == 0
    body = {"name": "vocabulary", "visibility": "private", "owner": "acme"}
    assert queria_api.calls == [("/api/datasets", body)]
    assert sent[0][0].endswith("/vocabulary/")
    assert "Published 2 entities" in capsys.readouterr().out


class Attached:
    """What `with_account_vocabulary` uses of a connection, on a local catalog."""

    def __init__(self, con) -> None:
        self.con = con

    def attach(self, dataset: str, alias: str) -> None:
        assert (dataset, alias) == ("acme/vocabulary", "own")

    def sql(self, query: str):
        return self.con.sql(query.replace("own.terms", "d.terms"))


def test_the_linter_reads_it(source: Path, remote: str, tmp_path: Path) -> None:
    vocabulary.publish(remote, vocabulary.read(source), author="acme", message="m")
    base = lint.Rules(
        (lint.Rule("jp.city", ("city_code",), pattern="[0-9]{5}"),),
        {"jp.city": "jp.city", "city": "jp.city"},
    )
    working = tmp_path / "read.sqlite"
    vocabulary._fdl("clone", remote, str(working))
    with vocabulary._opened(working) as con:
        rules = lint.with_account_vocabulary(base, Attached(con), "acme")
    columns = [
        {"name": "main_customer_id"},
        {"name": "buyer", "title": "顧客番号"},
        {"name": "sku", "entity": "acme.prodct"},
        {"name": "client", "entity": "acme.client"},
    ]
    assert [f[1:4] for c in columns for f in lint.lint_table(rules, "t", [c])] == [
        ("main_customer_id", "no entity", "acme.customer"),
        ("buyer", "no entity", "acme.customer"),
        ("sku", "unknown entity", "acme.prodct"),
    ]
    assert rules.find("main_customer_id", "").pattern == "(?:C[0-9]{6})"
    assert rules.find("mcd", "") == lint.Rule("jp.city", ("mcd",), (), "[0-9]{5}")


def test_an_account_without_a_vocabulary(queria_api, storage: str) -> None:
    with core.connect(storage) as con, pytest.raises(lint.LintError, match="acme/vocabulary"):
        lint.with_account_vocabulary(lint.Rules((), {}), con, "acme")
