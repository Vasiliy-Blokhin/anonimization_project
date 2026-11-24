"""Сравнение схем двух баз PostgreSQL (контроль изменений БД).

Сравниваются пользовательские схемы, таблицы/представления и поля
(тип, NULL/NOT NULL, значение по умолчанию) между «оригинальной» и
«изменённой» базами: добавленные, удалённые и изменённые объекты.
"""
from __future__ import annotations

from typing import Any

import psycopg2

from .pgdb import SYSTEM_SCHEMAS, PgConnectionParams, PgError


# ---------------------------------------------------------------------------
# Съём метаданных
# ---------------------------------------------------------------------------

def fetch_metadata(params: PgConnectionParams) -> dict[str, Any]:
    """Снимок структуры БД: схемы, таблицы/представления, поля."""
    try:
        conn = psycopg2.connect(
            host=params.host, port=params.port, dbname=params.dbname,
            user=params.user, password=params.password, connect_timeout=10)
    except psycopg2.Error as exc:
        raise PgError(f"нет подключения ({params.dbname}): {exc}") from exc
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nspname FROM pg_namespace "
                "WHERE nspname <> ALL(%s) AND nspname NOT LIKE 'pg_%%' ORDER BY 1",
                (list(SYSTEM_SCHEMAS),))
            schemas = sorted(r[0] for r in cur.fetchall())

            cur.execute(
                "SELECT n.nspname, c.relname, c.relkind FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','v','m','p') "
                "AND c.relname NOT LIKE 'pg_%%' ORDER BY 1,2", (schemas,))
            tables = [
                {"schema": sch, "name": name, "kind": {"r": "table", "p": "table",
                                                       "v": "view", "m": "matview"}[rk]}
                for sch, name, rk in cur.fetchall()]

            cur.execute(
                "SELECT n.nspname, c.relname, a.attname, "
                "format_type(a.atttypid, a.atttypmod), NOT a.attnotnull, "
                "pg_get_expr(ad.adbin, ad.adrelid) "
                "FROM pg_attribute a "
                "JOIN pg_class c ON c.oid = a.attrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "LEFT JOIN pg_attrdef ad "
                "ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum "
                "WHERE n.nspname = ANY(%s) AND a.attnum > 0 AND NOT a.attisdropped "
                "AND c.relkind IN ('r','v','m','p') ORDER BY 1,2,3", (schemas,))
            columns = [
                {"schema": sch, "table": tbl, "name": col,
                 "type": ctype, "nullable": nullable, "default": default}
                for sch, tbl, col, ctype, nullable, default in cur.fetchall()]
    finally:
        conn.close()
    return {"database": params.dbname, "schemas": schemas,
            "tables": tables, "columns": columns}


# ---------------------------------------------------------------------------
# Сравнение
# ---------------------------------------------------------------------------

def diff_metadata(original: dict, modified: dict) -> dict[str, Any]:
    """Diff двух снимков: original — эталон, modified — изменённая база.

    «Добавлено» — есть только в изменённой, «удалено» — только в оригинальной,
    «изменено» — поле есть в обеих, но различаются тип/NULL/умолчание.
    """
    def col_key(c: dict) -> tuple[str, str, str]:
        return (c["schema"], c["table"], c["name"])

    orig_schemas = set(original["schemas"])
    mod_schemas = set(modified["schemas"])

    orig_tables = {(t["schema"], t["name"]): t for t in original["tables"]}
    mod_tables = {(t["schema"], t["name"]): t for t in modified["tables"]}

    orig_cols = {col_key(c): c for c in original["columns"]}
    mod_cols = {col_key(c): c for c in modified["columns"]}

    schemas = {
        "added": sorted(mod_schemas - orig_schemas),
        "removed": sorted(orig_schemas - mod_schemas),
    }
    tables = {
        "added": [mod_tables[k] for k in sorted(mod_tables.keys() - orig_tables.keys())],
        "removed": [orig_tables[k] for k in sorted(orig_tables.keys() - mod_tables.keys())],
    }

    # поля сравниваем только в таблицах, присутствующих в обеих базах;
    # у таблиц, добавленных/удалённых целиком, поля не «дублируются» в diff
    common_tables = orig_tables.keys() & mod_tables.keys()
    added_cols, removed_cols, changed_cols = [], [], []
    for key in sorted(orig_cols.keys() & mod_cols.keys()):
        if key[:2] not in common_tables:
            continue
        left, right = orig_cols[key], mod_cols[key]
        if (left["type"], left["nullable"], left["default"]) != \
                (right["type"], right["nullable"], right["default"]):
            changed_cols.append({
                "schema": key[0], "table": key[1], "name": key[2],
                "original_type": left["type"], "modified_type": right["type"],
                "original_nullable": left["nullable"],
                "modified_nullable": right["nullable"],
                "original_default": left["default"],
                "modified_default": right["default"]})
    for key in sorted(mod_cols.keys() - orig_cols.keys()):
        if key[:2] in common_tables:
            added_cols.append(mod_cols[key])
    for key in sorted(orig_cols.keys() - mod_cols.keys()):
        if key[:2] in common_tables:
            removed_cols.append(orig_cols[key])
    columns = {"added": added_cols, "removed": removed_cols, "changed": changed_cols}

    return {
        "original_db": original.get("database"),
        "modified_db": modified.get("database"),
        "schemas": schemas,
        "tables": tables,
        "columns": columns,
        "total": {
            "schemas_added": len(schemas["added"]),
            "schemas_removed": len(schemas["removed"]),
            "tables_added": len(tables["added"]),
            "tables_removed": len(tables["removed"]),
            "columns_added": len(columns["added"]),
            "columns_removed": len(columns["removed"]),
            "columns_changed": len(changed_cols),
        },
    }


def compare_databases(original: PgConnectionParams,
                      modified: PgConnectionParams) -> dict[str, Any]:
    """Подключается к обеим БД и возвращает diff их схем."""
    try:
        left = fetch_metadata(original)
    except PgError as exc:
        raise PgError(f"Оригинальная БД — {exc}") from exc
    try:
        right = fetch_metadata(modified)
    except PgError as exc:
        raise PgError(f"Изменённая БД — {exc}") from exc
    return diff_metadata(left, right)
