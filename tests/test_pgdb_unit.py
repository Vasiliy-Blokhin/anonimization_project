"""Юнит-тесты движка PostgreSQL без живого сервера."""
from __future__ import annotations

from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer
from app.engine.pgdb import DbObject, PgConnectionParams, PgEngine

KW = KeywordSet.parse("customer, invoice, billing")


def _engine() -> PgEngine:
    return PgEngine(PgConnectionParams(), KW, NeutralNamer())


def _fake_catalog():
    return {
        "schemas": [DbObject("schema", "billing", "billing"), DbObject("schema", "public", "public")],
        "tables": [DbObject("table", "billing", "customers"),
                   DbObject("table", "billing", "customer_invoices"),
                   DbObject("table", "billing", "orders")],
        "views": [DbObject("view", "billing", "v_customer_summary")],
        "matviews": [],
        "columns": [DbObject("column", "billing", "customer_name", table="customers"),
                    DbObject("column", "billing", "invoice_amount", table="customer_invoices"),
                    DbObject("column", "billing", "id", table="orders")],
        "sequences": [DbObject("sequence", "billing", "customer_seq")],
        "indexes": [DbObject("index", "billing", "idx_customers_email", table="customers")],
        "constraints": [DbObject("constraint", "billing", "chk_invoice_amount", table="customer_invoices")],
        "functions": [DbObject("function", "billing", "get_customer_total", identity_args="p_customer_id int")],
        "triggers": [DbObject("trigger", "billing", "trg_customers_update", table="customers")],
        "types": [],
    }


def test_build_plan_selects_keyword_objects(monkeypatch):
    engine = _engine()
    monkeypatch.setattr(engine, "introspect", lambda conn: _fake_catalog())
    plan = engine.build_plan(conn=None)
    by_kind = {}
    for o in plan.objects:
        by_kind.setdefault(o.kind, []).append(o)
    # чувствительные объекты попали в план
    assert {o.name for o in by_kind["table"]} == {"customers", "customer_invoices"}
    assert {o.name for o in by_kind["schema"]} == {"billing"}
    assert by_kind["view"][0].name == "v_customer_summary"
    assert {o.name for o in by_kind["column"]} == {"customer_name", "invoice_amount"}
    assert by_kind["function"][0].name == "get_customer_total"
    assert by_kind["trigger"][0].name == "trg_customers_update"
    assert by_kind["constraint"][0].name == "chk_invoice_amount"
    # нейтральные имена сгенерированы и уникальны
    news = [o.new_name for o in plan.objects]
    assert all(news)
    assert len(set(news)) == len(news)
    # «orders.id» и public не затронуты
    assert "orders" not in {o.qualified for o in plan.objects}


def test_ddl_preview(monkeypatch):
    engine = _engine()
    monkeypatch.setattr(engine, "introspect", lambda conn: _fake_catalog())
    plan = engine.build_plan(conn=None)
    ddl = "\n".join(plan.ddl_preview())
    assert "ALTER SCHEMA" in ddl and "RENAME TO" in ddl
    assert "RENAME COLUMN" in ddl
    assert "пересоздать функцию" in ddl
    # в DDL нет ключевых слов в новых именах
    for line in ddl.splitlines():
        if "RENAME TO" in line:
            right = line.split("RENAME TO", 1)[1].lower()
            for kw in ("customer", "invoice", "billing"):
                assert kw not in right


def test_replace_in_sql():
    engine = _engine()
    mapping = {"billing": "sch_1", "customers": "tbl_1", "customer_name": "fld_1_txt"}
    sql = 'SELECT c.customer_name FROM billing.customers c WHERE c.customer_name = \'x\''
    out = engine._replace_in_sql(sql, mapping)
    assert "sch_1.tbl_1" in out
    assert "fld_1_txt" in out
    assert "customer" not in out
    # слова с общим префиксом не портятся
    out2 = engine._replace_in_sql("customers_backup", {"customers": "tbl_1"})
    assert out2 == "customers_backup"


class _FakeCursor:
    """Минимальный курсор для проверки SQL усечения."""

    def __init__(self, pk=None, partitions=()):
        self.pk = pk or []
        self.partitions = list(partitions)
        self.rowcount = 0
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))
        if "pg_inherits" in sql:
            self._rows = [(p,) for p in self.partitions]
        elif "indisprimary" in sql:
            self._rows = [(a,) for a in self.pk]
        elif sql.startswith("DELETE"):
            self.rowcount = 42
        else:
            self._rows = []

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_abstract_value_expr_covers_common_types():
    assert "int4" in PgEngine._abstract_value_expr("int4")
    assert "md5" in PgEngine._abstract_value_expr("text")
    assert "1970-01-01" in PgEngine._abstract_value_expr("date")
    assert "uuid" in PgEngine._abstract_value_expr("uuid")
    assert PgEngine._abstract_value_expr("") == "NULL"
    assert PgEngine._abstract_value_expr("_my_enum") == "NULL"


def test_truncate_relation_by_primary_key():
    cur = _FakeCursor(pk=["id"])
    deleted = PgEngine._truncate_relation(cur, PgEngine._q, "public",
                                          "orders", "r", 15)
    assert deleted == 42
    delete_sql = next(s for s, _ in cur.queries if s.startswith("DELETE"))
    assert '("id") NOT IN (SELECT ("id") FROM "public"."orders" LIMIT %s)' in delete_sql


def test_truncate_relation_without_pk_uses_ctid():
    cur = _FakeCursor(pk=[])
    deleted = PgEngine._truncate_relation(cur, PgEngine._q, "public",
                                          "logs", "r", 10)
    assert deleted == 42
    delete_sql = next(s for s, _ in cur.queries if s.startswith("DELETE"))
    assert "ctid" in delete_sql


def test_truncate_partitioned_parent_delegates_to_partitions():
    cur = _FakeCursor(partitions=["public.orders_2025", "public.orders_2026"])
    deleted = PgEngine._truncate_relation(cur, PgEngine._q, "public",
                                          "orders", "p", 20)
    assert deleted == 84  # 42 на каждую партицию
    delete_sqls = [s for s, _ in cur.queries if s.startswith("DELETE")]
    assert len(delete_sqls) == 2
