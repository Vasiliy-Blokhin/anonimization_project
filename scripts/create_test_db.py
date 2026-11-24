"""Создание тестовой БД PostgreSQL для проверки сервиса.

Создаёт базу ``anonym_test`` с демо-схемами: таблицы с «чувствительными»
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
CREATE OR REPLACE FUNCTION order_core.log_item_change()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE NOTICE 'order item row changed';
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_item_bonus_update
    BEFORE UPDATE ON order_core.order_items
    FOR EACH ROW EXECUTE FUNCTION order_core.log_item_change();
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
        cur.execute("SELECT count(*) FROM order_core.order_units")
        orders = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM shop_personnel.shop_employees")
        employees = cur.fetchone()[0]
    conn.close()
    print(f"Готово: база {args.dbname}, схем: order_core, delivery_control, shop_personnel")
    print(f"Строк: order_units={orders}, shop_employees={employees}")
    print("Проверка представления: SELECT * FROM order_core.v_order_load;")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
