"""Интеграционные тесты движка PostgreSQL.

Требуют локальный PostgreSQL. Пароль передаётся через переменную окружения
PGPASSWORD (пользователь PGUSER, хост PGHOST, порт PGPORT). Без доступа
тесты пропускаются (skip), чтобы не ломать прогон вне контура.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg2
import pytest

from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer
from app.engine.pgdb import PgConnectionParams, PgEngine

SCHEMA_SQL = (Path(__file__).resolve().parent.parent / "test_projects"
              / "demo_backend" / "db" / "schema.sql").read_text(encoding="utf-8")

TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION reactor_core.log_assembly_change()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_assembly_burnup_update
    BEFORE UPDATE ON reactor_core.fuel_assemblies
    FOR EACH ROW EXECUTE FUNCTION reactor_core.log_assembly_change();
"""

DB = "anonym_test_pytest"
KW = KeywordSet.parse("reactor, radiation, dosimeter, assembly, employee")


def _params(dbname: str) -> PgConnectionParams:
    return PgConnectionParams(
        host=os.environ.get("PGHOST", "localhost"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=dbname,
        user=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD", ""),
    )


def _can_connect() -> bool:
    try:
        conn = psycopg2.connect(
            host=_params("postgres").host, port=_params("postgres").port,
            dbname="postgres", user=_params("postgres").user,
            password=_params("postgres").password, connect_timeout=5)
        conn.close()
        return True
    except psycopg2.Error:
        return False


pytestmark = pytest.mark.skipif(
    os.environ.get("PGPASSWORD") is None or not _can_connect(),
    reason="нет доступа к PostgreSQL (задайте PGPASSWORD/PGUSER)")


@pytest.fixture()
def pg_engine(manager):
    """Тестовая БД со схемой, прогон apply+restore, затем cleanup."""
    admin = psycopg2.connect(
        host=_params("postgres").host, port=_params("postgres").port,
        dbname="postgres", user=_params("postgres").user,
        password=_params("postgres").password, connect_timeout=10)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DB,))
        if cur.fetchone():
            cur.execute(f'DROP DATABASE "{DB}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{DB}"')
    admin.close()

    conn = psycopg2.connect(
        host=_params(DB).host, port=_params(DB).port, dbname=DB,
        user=_params(DB).user, password=_params(DB).password, connect_timeout=10)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        cur.execute(TRIGGER_SQL)
    conn.close()

    engine = PgEngine(_params(DB), KW, NeutralNamer())
    yield engine

    admin = psycopg2.connect(
        host=_params("postgres").host, port=_params("postgres").port,
        dbname="postgres", user=_params("postgres").user,
        password=_params("postgres").password, connect_timeout=10)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE "{DB}" WITH (FORCE)')
    admin.close()


def _catalog_names(engine: PgEngine) -> str:
    with engine.connect() as conn:
        objects = engine.introspect(conn)
    parts = []
    for kind, objs in objects.items():
        for o in objs:
            parts.append(f"{kind}:{o.qualified}")
    return "\n".join(parts)


def _rows_total(engine: PgEngine) -> int:
    """Суммарное число строк по всем пользовательским таблицам."""
    with engine.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT n.nspname, c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE c.relkind='r' AND n.nspname NOT LIKE 'pg_%' "
                "AND n.nspname <> 'information_schema'")
            total = 0
            for schema, table in cur.fetchall():
                cur.execute(f'SELECT count(*) FROM "{schema}"."{table}"')
                total += cur.fetchone()[0]
    return total


def _view_count(engine: PgEngine) -> int:
    with engine.connect() as conn:
        objects = engine.introspect(conn)
    views = objects["views"] + objects["matviews"]
    assert len(views) == 1, views
    with engine.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(f'SELECT count(*) FROM "{views[0].schema}"."{views[0].name}"')
            return cur.fetchone()[0]


def test_apply_and_restore(pg_engine, manager, tmp_path):
    storage_proj = manager.create_project("PG-тест", str(tmp_path / "x"))
    storage = manager.storage_for(storage_proj["slug"])

    rows_before = _rows_total(pg_engine)
    names_before = _catalog_names(pg_engine)
    for kw in ("reactor", "radiation", "assembly", "employee", "dosimeter"):
        assert kw in names_before.lower()

    # план
    with pg_engine.connect() as conn:
        plan = pg_engine.build_plan(conn)
    kinds = {o.kind for o in plan.objects}
    assert {"schema", "table", "column", "view", "index",
            "constraint", "function", "trigger"} <= kinds
    assert len(plan.objects) >= 20

    # применение
    session_id = storage.create_session("db", "apply")
    result = pg_engine.apply(storage, session_id)
    storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
    assert not result["errors"], result["errors"]

    names_after = _catalog_names(pg_engine)
    for kw in ("reactor", "radiation", "assembly", "employee", "dosimeter"):
        assert kw not in names_after.lower(), f"{kw} остался в каталоге"
    # данные не тронуты
    assert _rows_total(pg_engine) == rows_before
    # представление рабочее
    assert _view_count(pg_engine) >= 1

    # восстановление (все применённые изменения)
    session_id = storage.create_session("db", "restore")
    result = pg_engine.restore(storage)
    storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
    assert not result["errors"], result["errors"]

    names_restored = _catalog_names(pg_engine)
    for kw in ("reactor", "radiation", "assembly", "employee", "dosimeter"):
        assert kw in names_restored.lower(), f"{kw} не восстановлен"
    # каталог полностью идентичен исходному — ни одного «утёкшего»
    # обезличенного объекта (представления, функции, триггеры)
    assert sorted(names_restored.splitlines()) == sorted(names_before.splitlines())
    # после restore не остаётся «утёкших» обезличенных триггеров:
    # ровно один триггер с исходным именем
    trigger_lines = [l for l in names_restored.splitlines()
                     if l.startswith("triggers:")]
    assert len(trigger_lines) == 1, trigger_lines
    assert trigger_lines[0].endswith(".trg_assembly_burnup_update"), trigger_lines
    assert _rows_total(pg_engine) == rows_before
    storage.close()
