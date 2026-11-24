"""Тесты контроля изменений БД (сравнение схем двух баз PostgreSQL).

diff_metadata — чистая функция (PostgreSQL не нужен); интеграционные тесты
и тест API требуют локальный PostgreSQL, без доступа пропускаются (skip).
"""
from __future__ import annotations

import uuid

import psycopg2
import pytest

from conftest import pg_params, requires_pg

from app.engine.dbcompare import compare_databases, diff_metadata
from app.engine.pgdb import PgConnectionParams


# ---------------------------------------------------------------------------
# diff_metadata — чистая логика
# ---------------------------------------------------------------------------

def _meta(database="db", schemas=("public",), tables=(("public", "t1", "table"),),
          columns=()):
    return {
        "database": database,
        "schemas": list(schemas),
        "tables": [{"schema": s, "name": n, "kind": k} for s, n, k in tables],
        "columns": [
            {"schema": s, "table": t, "name": c, "type": ctype,
             "nullable": nullable, "default": default}
            for s, t, c, ctype, nullable, default in columns],
    }


def test_diff_identical():
    cols = [("public", "t1", "id", "integer", False, None)]
    res = diff_metadata(_meta(columns=cols), _meta(columns=cols))
    assert not any(res["total"].values())
    assert res["original_db"] == res["modified_db"] == "db"


def test_diff_schemas_and_tables():
    orig = _meta(schemas=("public", "old"),
                 tables=(("public", "t1", "table"), ("old", "t2", "table")))
    mod = _meta(schemas=("public", "new"),
                tables=(("public", "t1", "table"), ("new", "t3", "view")))
    res = diff_metadata(orig, mod)
    assert res["schemas"]["added"] == ["new"]
    assert res["schemas"]["removed"] == ["old"]
    assert [(t["schema"], t["name"], t["kind"]) for t in res["tables"]["added"]] \
        == [("new", "t3", "view")]
    assert [(t["schema"], t["name"]) for t in res["tables"]["removed"]] \
        == [("old", "t2")]


def test_diff_columns_added_removed_changed():
    orig = _meta(columns=[
        ("public", "t1", "id", "integer", False, None),
        ("public", "t1", "name", "text", True, None),
        ("public", "t1", "gone", "text", True, None),
    ])
    mod = _meta(columns=[
        ("public", "t1", "id", "integer", False, None),
        ("public", "t1", "name", "varchar(50)", False, "'x'::text"),
        ("public", "t1", "extra", "boolean", True, None),
    ])
    res = diff_metadata(orig, mod)
    assert [c["name"] for c in res["columns"]["added"]] == ["extra"]
    assert [c["name"] for c in res["columns"]["removed"]] == ["gone"]
    changed = res["columns"]["changed"]
    assert [c["name"] for c in changed] == ["name"]
    assert changed[0]["original_type"] == "text"
    assert changed[0]["modified_type"] == "varchar(50)"
    assert changed[0]["original_nullable"] is True
    assert changed[0]["modified_nullable"] is False
    assert changed[0]["original_default"] is None
    assert changed[0]["modified_default"] == "'x'::text"


def test_diff_columns_of_renamed_table_not_duplicated():
    """Поля целиком добавленной/удалённой таблицы в diff полей не попадают:
    таблица уже показана отдельной строкой."""
    orig = _meta(tables=(("public", "t1", "table"), ("old", "t2", "table")),
                 columns=[("public", "t1", "id", "integer", False, None),
                          ("old", "t2", "col", "text", True, None)])
    mod = _meta(tables=(("public", "t1", "table"), ("new", "t3", "table")),
                columns=[("public", "t1", "id", "integer", False, None),
                         ("new", "t3", "col", "text", True, None)])
    res = diff_metadata(orig, mod)
    assert res["columns"]["added"] == []
    assert res["columns"]["removed"] == []
    assert res["columns"]["changed"] == []


# ---------------------------------------------------------------------------
# Интеграция с PostgreSQL + REST API
# ---------------------------------------------------------------------------

ORIG_SQL = """
CREATE SCHEMA core;
CREATE SCHEMA legacy;
CREATE TABLE core.devices (id integer PRIMARY KEY, title text, note text);
CREATE TABLE legacy.old_stuff (id integer);
"""

MOD_SQL = """
CREATE SCHEMA core;
CREATE SCHEMA fresh;
CREATE TABLE core.devices (id integer PRIMARY KEY, title varchar(50) NOT NULL,
                           active boolean);
CREATE TABLE fresh.new_stuff (id integer);
"""


@pytest.fixture()
def two_dbs():
    """Пара тестовых баз: «оригинальная» и «изменённая»."""
    admin = psycopg2.connect(dbname="postgres", connect_timeout=10, **pg_params())
    admin.autocommit = True
    names = {"orig": f"anontest_diff_o_{uuid.uuid4().hex[:8]}",
             "mod": f"anontest_diff_m_{uuid.uuid4().hex[:8]}"}
    with admin.cursor() as cur:
        for db in names.values():
            cur.execute(f'CREATE DATABASE "{db}"')
    admin.close()
    for tag, sql in (("orig", ORIG_SQL), ("mod", MOD_SQL)):
        conn = psycopg2.connect(dbname=names[tag], connect_timeout=10, **pg_params())
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.close()

    def params(tag: str) -> PgConnectionParams:
        p = pg_params()
        return PgConnectionParams(host=p["host"], port=p["port"], dbname=names[tag],
                                  user=p["user"], password=p["password"])

    yield params("orig"), params("mod"), names

    admin = psycopg2.connect(dbname="postgres", connect_timeout=10, **pg_params())
    admin.autocommit = True
    with admin.cursor() as cur:
        for db in names.values():
            cur.execute(f'DROP DATABASE "{db}" WITH (FORCE)')
    admin.close()


@requires_pg
def test_compare_databases_pg(two_dbs):
    orig, mod, names = two_dbs
    res = compare_databases(orig, mod)
    assert res["original_db"] == names["orig"]
    assert res["modified_db"] == names["mod"]
    assert res["schemas"]["added"] == ["fresh"]
    assert res["schemas"]["removed"] == ["legacy"]
    assert [(t["schema"], t["name"]) for t in res["tables"]["added"]] \
        == [("fresh", "new_stuff")]
    assert [(t["schema"], t["name"]) for t in res["tables"]["removed"]] \
        == [("legacy", "old_stuff")]
    assert [c["name"] for c in res["columns"]["added"]] == ["active"]
    assert [c["name"] for c in res["columns"]["removed"]] == ["note"]
    changed = res["columns"]["changed"]
    assert [c["name"] for c in changed] == ["title"]
    assert changed[0]["original_type"] == "text"
    assert changed[0]["modified_type"].startswith("character varying(50)")
    assert changed[0]["original_nullable"] is True
    assert changed[0]["modified_nullable"] is False


@requires_pg
def test_compare_databases_unreachable(two_dbs):
    orig, mod, _ = two_dbs
    bad = PgConnectionParams(host="no-such-host", dbname="x",
                             user=orig.user, password=orig.password)
    with pytest.raises(Exception, match="Оригинальная БД"):
        compare_databases(bad, mod)
    with pytest.raises(Exception, match="Изменённая БД"):
        compare_databases(orig, bad)


@requires_pg
def test_api_db_compare(client, two_dbs, tmp_path):
    orig, mod, _ = two_dbs
    res = client.post("/api/projects",
                      json={"name": "diff-тест", "root_dir": str(tmp_path)})
    assert res.status_code == 200, res.text
    slug = res.json()["slug"]

    def body(p: PgConnectionParams) -> dict:
        return {"host": p.host, "port": p.port, "dbname": p.dbname,
                "user": p.user, "password": p.password}

    res = client.post(f"/api/projects/{slug}/db/compare",
                      json={"original": body(orig), "modified": body(mod)})
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["total"]["schemas_added"] == 1
    assert data["total"]["tables_removed"] == 1
    assert data["total"]["columns_changed"] == 1

    # одна и та же база — идентичны, различий нет
    res = client.post(f"/api/projects/{slug}/db/compare",
                      json={"original": body(orig), "modified": body(orig)})
    assert res.status_code == 200
    assert not any(res.json()["total"].values())
    assert res.json()["message"]

    # недоступная база — 400 с указанием, какая из двух
    res = client.post(f"/api/projects/{slug}/db/compare",
                      json={"original": {"host": "no-such-host", "dbname": "x"},
                            "modified": body(mod)})
    assert res.status_code == 400
    assert "Оригинальная БД" in res.json()["detail"]

    client.delete(f"/api/projects/{slug}")
