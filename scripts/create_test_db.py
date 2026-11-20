"""Создание тестовой БД PostgreSQL для проверки сервиса.

Создаёт базу ``anonym_test`` со схемой ``billing``: таблицы с «чувствительными»
именами, представление, функцию, триггер, последовательность, индексы и тестовые
данные. Идемпотентно: пересоздаёт базу при повторном запуске.

Пример:
    python scripts/create_test_db.py --password mysecret
    python scripts/create_test_db.py --drop  (удалить тестовую базу)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import psycopg2

SCHEMA_SQL = (Path(__file__).parent.parent / "test_projects" / "demo_backend" / "db" / "schema.sql").read_text(
    encoding="utf-8")

TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION reactor_core.log_assembly_change()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE NOTICE 'fuel assembly row changed';
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_assembly_burnup_update
    BEFORE UPDATE ON reactor_core.fuel_assemblies
    FOR EACH ROW EXECUTE FUNCTION reactor_core.log_assembly_change();
"""


def connect_admin(args, dbname: str = "postgres"):
    return psycopg2.connect(
        host=args.host, port=args.port, dbname=dbname,
        user=args.user, password=args.password, connect_timeout=10,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Создание тестовой БД anonym_test")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=5432)
    parser.add_argument("--user", default="postgres")
    parser.add_argument("--password", default="")
    parser.add_argument("--dbname", default="anonym_test")
    parser.add_argument("--drop", action="store_true", help="удалить тестовую базу")
    args = parser.parse_args()

    try:
        conn = connect_admin(args)
    except psycopg2.Error as exc:
        print(f"Ошибка подключения: {exc}", file=sys.stderr)
        return 1
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (args.dbname,))
        exists = cur.fetchone() is not None
        if exists and not args.drop:
            cur.execute(f'DROP DATABASE "{args.dbname}" WITH (FORCE)')
            print(f"База {args.dbname} существовала — пересоздаю")
        if args.drop:
            if exists:
                cur.execute(f'DROP DATABASE "{args.dbname}" WITH (FORCE)')
                print(f"База {args.dbname} удалена")
            else:
                print("База не существует — нечего удалять")
            conn.close()
            return 0
        cur.execute(f'CREATE DATABASE "{args.dbname}"')
    conn.close()

    conn = connect_admin(args, args.dbname)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        cur.execute(TRIGGER_SQL)
        cur.execute("SELECT count(*) FROM reactor_core.reactor_units")
        reactors = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM npp_personnel.plant_employees")
        employees = cur.fetchone()[0]
    conn.close()
    print(f"Готово: база {args.dbname}, схем: reactor_core, radiation_control, npp_personnel")
    print(f"Строк: reactor_units={reactors}, plant_employees={employees}")
    print("Проверка представления: SELECT * FROM reactor_core.v_reactor_load;")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
