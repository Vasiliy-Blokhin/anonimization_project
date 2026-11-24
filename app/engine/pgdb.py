"""Движок обезличивания PostgreSQL.

Меняются имена объектов: схемы, таблицы, колонки, представления,
матпредставления, последовательности, индексы, ограничения, триггеры,
функции, типы. Данные в полях по умолчанию не трогаются, но по запросу:
  - replace_data — значения переименованных колонок заменяются абстрактными,
    соответствующими типу поля (число, строка, дата, uuid и т.п.);
  - truncate_rows — каждая таблица усечается до первых N строк.
Обе операции необратимы: восстановление возвращает только имена.

Порядок применения (учитывает зависимости PostgreSQL):
  1. схемы
  2. представления/матпредставления — пересоздание с новыми именами
  3. таблицы
  4. колонки
  5. ограничения (каскадно переименовывают автоиндексы)
  6. индексы
  7. последовательности (owned уже переименовались автоматически)
  8. функции — drop/create с обезличенными идентификаторами
  9. триггеры — drop/create

После переименования схем план перестраивается на обновлённом каталоге
(нейминг мемоизирован — имена остаются теми же). Определения
представлений, функций и триггеров обезличиваются полностью: заменяются
и известные имена объектов, и оставшиеся идентификаторы с ключевыми
словами (аргументы функций, алиасы и т.п.).

Восстановление — в обратном порядке по журналу, с опорой на сохранённые
определения (pg_object_backups).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import psycopg2

from .keywords import KeywordSet
from .namer import NeutralNamer

SYSTEM_SCHEMAS = ("pg_catalog", "information_schema", "pg_toast")


class PgError(Exception):
    pass


@dataclass
class PgConnectionParams:
    host: str = "localhost"
    port: int = 5432
    dbname: str = "postgres"
    user: str = "postgres"
    password: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "PgConnectionParams":
        return cls(
            host=data.get("host", "localhost"),
            port=int(data.get("port", 5432)),
            dbname=data.get("dbname", "postgres"),
            user=data.get("user", "postgres"),
            password=data.get("password", ""),
        )


@dataclass
class DbObject:
    kind: str            # schema|table|view|matview|column|sequence|index|constraint|function|trigger|type
    schema: str
    name: str
    table: str | None = None          # для column/constraint/trigger/index
    identity_args: str | None = None  # для function
    new_name: str | None = None

    @property
    def qualified(self) -> str:
        if self.kind in ("column", "constraint", "trigger") and self.table:
            return f"{self.schema}.{self.table}.{self.name}"
        if self.kind == "schema":
            return self.name
        return f"{self.schema}.{self.name}"


@dataclass
class DbPlan:
    objects: list[DbObject] = field(default_factory=list)

    def by_kind(self, kind: str) -> list[DbObject]:
        return [o for o in self.objects if o.kind == kind]

    def ddl_preview(self) -> list[str]:
        out: list[str] = []
        for o in self.objects:
            q = lambda s: f'"{s}"'
            if o.kind == "schema":
                out.append(f"ALTER SCHEMA {q(o.name)} RENAME TO {q(o.new_name)};")
            elif o.kind == "table":
                out.append(f"ALTER TABLE {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)};")
            elif o.kind == "column":
                out.append(
                    f"ALTER TABLE {q(o.schema)}.{q(o.table or '')} "
                    f"RENAME COLUMN {q(o.name)} TO {q(o.new_name)};")
            elif o.kind == "view":
                out.append(f"CREATE OR REPLACE VIEW {q(o.schema)}.{q(o.new_name or o.name)} AS ...;")
            elif o.kind == "matview":
                out.append(f"CREATE MATERIALIZED VIEW {q(o.schema)}.{q(o.new_name or o.name)} AS ...;")
            elif o.kind == "sequence":
                out.append(f"ALTER SEQUENCE {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)};")
            elif o.kind == "index":
                out.append(f"ALTER INDEX {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)};")
            elif o.kind == "constraint":
                out.append(
                    f"ALTER TABLE {q(o.schema)}.{q(o.table or '')} "
                    f"RENAME CONSTRAINT {q(o.name)} TO {q(o.new_name)};")
            elif o.kind == "trigger":
                out.append(f"-- пересоздать триггер {q(o.name)} -> {q(o.new_name or o.name)}")
            elif o.kind == "function":
                out.append(f"-- пересоздать функцию {q(o.name)} -> {q(o.new_name)}")
            elif o.kind == "type":
                out.append(f"ALTER TYPE {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)};")
        return out


class PgEngine:
    def __init__(self, params: PgConnectionParams, keywords: KeywordSet,
                 namer: NeutralNamer | None = None):
        self.params = params
        self.keywords = keywords
        self.namer = namer or NeutralNamer()

    # ---------- подключение ----------

    def connect(self):
        try:
            conn = psycopg2.connect(
                host=self.params.host,
                port=self.params.port,
                dbname=self.params.dbname,
                user=self.params.user,
                password=self.params.password,
                connect_timeout=10,
            )
        except psycopg2.Error as exc:
            raise PgError(f"Нет подключения к PostgreSQL: {exc}") from exc
        conn.autocommit = True
        return conn

    def test_connection(self) -> dict[str, Any]:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database(), current_user, current_setting('server_version')")
                db, user, version = cur.fetchone()
        return {"database": db, "user": user, "version": version}

    # ---------- интроспекция ----------

    def introspect(self, conn) -> dict[str, list[DbObject]]:
        objects: dict[str, list[DbObject]] = {
            "schemas": [], "tables": [], "views": [], "matviews": [],
            "columns": [], "sequences": [], "indexes": [], "constraints": [],
            "functions": [], "triggers": [], "types": [],
        }
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nspname FROM pg_namespace "
                "WHERE nspname <> ALL(%s) AND nspname NOT LIKE 'pg_%%' ORDER BY 1",
                (list(SYSTEM_SCHEMAS),))
            schemas = [r[0] for r in cur.fetchall()]
            objects["schemas"] = [DbObject("schema", s, s) for s in schemas]
            if not schemas:
                return objects

            cur.execute(
                "SELECT n.nspname, c.relname, c.relkind FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','v','m','S','p') "
                "AND c.relname NOT LIKE 'pg_%%' ORDER BY 1,2", (schemas,))
            for sch, name, relkind in cur.fetchall():
                if relkind in ("r", "p"):
                    objects["tables"].append(DbObject("table", sch, name))
                elif relkind == "v":
                    objects["views"].append(DbObject("view", sch, name))
                elif relkind == "m":
                    objects["matviews"].append(DbObject("matview", sch, name))
                elif relkind == "S":
                    objects["sequences"].append(DbObject("sequence", sch, name))

            cur.execute(
                "SELECT table_schema, table_name, column_name "
                "FROM information_schema.columns WHERE table_schema = ANY(%s) "
                "ORDER BY 1,2,3", (schemas,))
            for sch, tbl, col in cur.fetchall():
                objects["columns"].append(DbObject("column", sch, col, table=tbl))

            cur.execute(
                "SELECT schemaname, tablename, indexname FROM pg_indexes "
                "WHERE schemaname = ANY(%s) ORDER BY 1,2,3", (schemas,))
            for sch, tbl, idx in cur.fetchall():
                objects["indexes"].append(DbObject("index", sch, idx, table=tbl))

            cur.execute(
                "SELECT n.nspname, t.relname, con.conname FROM pg_constraint con "
                "JOIN pg_class t ON t.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "WHERE n.nspname = ANY(%s) ORDER BY 1,2,3", (schemas,))
            for sch, tbl, con in cur.fetchall():
                objects["constraints"].append(DbObject("constraint", sch, con, table=tbl))

            cur.execute(
                "SELECT n.nspname, p.proname, pg_get_function_identity_arguments(p.oid), "
                "pg_get_functiondef(p.oid) FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = ANY(%s) AND p.prokind IN ('f','p') ORDER BY 1,2",
                (schemas,))
            for sch, fn, ident_args, _fundef in cur.fetchall():
                objects["functions"].append(
                    DbObject("function", sch, fn, identity_args=ident_args))

            cur.execute(
                "SELECT n.nspname, tg.tgname, t.relname, pg_get_triggerdef(tg.oid) "
                "FROM pg_trigger tg JOIN pg_class t ON t.oid = tg.tgrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "WHERE NOT tg.tgisinternal AND n.nspname = ANY(%s) ORDER BY 1,2", (schemas,))
            for sch, tg, tbl, _def in cur.fetchall():
                objects["triggers"].append(DbObject("trigger", sch, tg, table=tbl))

            cur.execute(
                "SELECT n.nspname, t.typname FROM pg_type t "
                "JOIN pg_namespace n ON n.oid = t.typnamespace "
                "WHERE t.typtype = 'e' AND n.nspname = ANY(%s) ORDER BY 1,2", (schemas,))
            for sch, typ in cur.fetchall():
                objects["types"].append(DbObject("type", sch, typ))
        return objects

    # ---------- план ----------

    def build_plan(self, conn) -> DbPlan:
        objects = self.introspect(conn)
        plan = DbPlan()

        def touched(name: str) -> bool:
            return self.keywords.match_substring(name) is not None

        for kind in ("schemas", "tables", "views", "matviews", "sequences",
                     "indexes", "constraints", "functions", "triggers", "types"):
            for obj in objects[kind]:
                if touched(obj.name):
                    obj.new_name = self.namer.full_name(obj.name, obj.kind)
                    plan.objects.append(obj)
        for col in objects["columns"]:
            if touched(col.name):
                col.new_name = self.namer.full_name(col.name, "column")
                plan.objects.append(col)
        return plan

    # ---------- обезличивание SQL-текстов ----------

    @staticmethod
    def _replace_in_sql(sql: str, mapping: dict[str, str]) -> str:
        out = sql
        for old in sorted(mapping, key=len, reverse=True):
            # границы токена — по Unicode: кириллица рядом с именем тоже «склеивает» его в чужой токен
            rx = re.compile(r"(?<!\w)" + re.escape(old) + r"(?!\w)")
            out = rx.sub(lambda m, new=mapping[old]: new, out)
        return out

    # буквы любого алфавита (латиница, кириллица), цифры и подчёркивание
    _SQL_IDENT_RE = re.compile(r"[^\W\d]\w*")

    _TYPE_STARTERS = (
        "smallint", "integer", "int", "int2", "int4", "int8", "bigint",
        "numeric", "decimal", "real", "double", "float", "float4", "float8",
        "character", "varchar", "char", "text", "timestamp", "date", "time",
        "boolean", "bool", "bytea", "json", "jsonb", "uuid", "void",
        "record", "name", "oid", "money", "bit", "inet", "cidr", "macaddr",
        "interval", "serial", "bigserial",
    )

    @classmethod
    def _strip_arg_names(cls, identity_args: str) -> str:
        """'p_customer_id integer, amount numeric(12,2)' -> 'integer, numeric(12,2)'.

        regprocedure и DROP FUNCTION требуют сигнатуру без имён аргументов.
        """
        out: list[str] = []
        for arg in (identity_args or "").split(","):
            arg = arg.strip()
            if not arg:
                continue
            toks = arg.split()
            while toks and toks[0].upper() in ("IN", "OUT", "INOUT", "VARIADIC"):
                toks = toks[1:]
            if toks:
                base = toks[0].split("(")[0].lower()
                if base not in cls._TYPE_STARTERS and len(toks) > 1:
                    toks = toks[1:]
            out.append(" ".join(toks))
        return ", ".join(out)

    def _anonymize_sql(self, sql: str, mapping: dict[str, str]) -> str:
        """Заменить известные имена и замаскировать остальные идентификаторы
        с ключевыми словами (аргументы функций, алиасы представлений и т.п.)."""
        out = self._replace_in_sql(sql, mapping)

        def mask(m: re.Match) -> str:
            ident = m.group(0)
            masked = self.namer.segment_mask(ident, self.keywords)
            return masked if masked else ident

        # защита строковых литералов от маскировки
        literals: list[str] = []
        def stash(m: re.Match) -> str:
            literals.append(m.group(0))
            return f"\x00{len(literals) - 1}\x00"
        out = re.sub(r"'(?:[^']|'')*'", stash, out)
        out = self._SQL_IDENT_RE.sub(mask, out)
        return re.sub(r"\x00(\d+)\x00", lambda m: literals[int(m.group(1))], out)

    def _rename_mapping(self, plan: DbPlan) -> dict[str, str]:
        kinds = {"schema", "table", "column", "view", "matview",
                 "sequence", "function", "type"}
        return {o.name: o.new_name for o in plan.objects
                if o.kind in kinds and o.new_name}

    @staticmethod
    def _q(ident: str) -> str:
        return '"' + ident.replace('"', '""') + '"'

    # ---------- абстрактные значения по типу поля ----------

    _ABSTRACT_VALUE_EXPRS = {
        "int2": "(random() * 32767)::int2",
        "int4": "(random() * 2147483647)::int4",
        "int8": "(random() * 9223372036854775807)::int8",
        "float4": "(random() * 1000)::float4",
        "float8": "random() * 1000",
        "numeric": "round(random() * 1000, 2)",
        "bool": "(random() < 0.5)",
        "text": "left(md5(random()::text), 12)",
        "varchar": "left(md5(random()::text), 12)",
        "bpchar": "left(md5(random()::text), 12)",
        "char": "left(md5(random()::text), 12)",
        "name": "left(md5(random()::text), 12)",
        "date": "(date '1970-01-01' + (random() * 20000)::int)",
        "timestamp": "(timestamp '1970-01-01 00:00:00' "
                     "+ (random() * 20000)::int * interval '1 day')",
        "timestamptz": "(timestamptz '1970-01-01 00:00:00+00' "
                       "+ (random() * 20000)::int * interval '1 day')",
        "time": "(time '00:00:00' + (random() * 86399)::int * interval '1 second')",
        "timetz": "(timetz '00:00:00+00' + (random() * 86399)::int "
                  "* interval '1 second')",
        "uuid": "md5(random()::text)::uuid",
        "json": '\'{"value":1}\'::json',
        "jsonb": '\'{"value":1}\'::jsonb',
        "bytea": "decode('00', 'hex')",
        "interval": "interval '1 day'",
        "inet": "'192.168.0.1'::inet",
        "cidr": "'192.168.0.0/24'::cidr",
        "macaddr": "'08:00:2b:01:02:03'::macaddr",
        "money": "1.00::money",
        "oid": "1",
        "bit": "B'0'",
        "varbit": "B'0'",
    }

    @classmethod
    def _abstract_value_expr(cls, udt_name: str) -> str:
        """SQL-выражение абстрактного значения для udt_name (NULL по умолчанию)."""
        return cls._ABSTRACT_VALUE_EXPRS.get((udt_name or "").lower(), "NULL")

    # ---------- усечение таблицы до первых N строк ----------

    @staticmethod
    def _truncate_relation(cur, q, sch: str, tbl: str, relkind: str,
                           limit: int) -> int:
        """Удалить «лишние» строки; вернуть число удалённых.

        Порядок — по первичному ключу, если он есть (стабильно), иначе по ctid.
        Партиционированная таблица усечается по партициям.
        """
        qt = f"{q(sch)}.{q(tbl)}"
        if relkind == "p":
            cur.execute(
                "SELECT inhrelid::regclass::text FROM pg_inherits "
                "WHERE inhparent = %s::regclass", (f"{sch}.{tbl}",))
            parts = [r[0] for r in cur.fetchall()]
            if parts:
                deleted = 0
                for part in parts:
                    cur.execute(
                        f"DELETE FROM {part} WHERE ctid NOT IN "
                        f"(SELECT ctid FROM {part} LIMIT %s)", (limit,))
                    deleted += max(cur.rowcount, 0)
                return deleted
        cur.execute(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid "
            "AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = %s::regclass AND i.indisprimary "
            "ORDER BY a.attnum", (f"{sch}.{tbl}",))
        pks = [r[0] for r in cur.fetchall()]
        if pks:
            key = "(" + ", ".join(q(a) for a in pks) + ")"
            cur.execute(
                f"DELETE FROM {qt} WHERE {key} NOT IN "
                f"(SELECT {key} FROM {qt} LIMIT %s)", (limit,))
        else:
            cur.execute(
                f"DELETE FROM {qt} WHERE ctid NOT IN "
                f"(SELECT ctid FROM {qt} LIMIT %s)", (limit,))
        return max(cur.rowcount, 0)

    # ---------- применение ----------

    def apply(self, storage, session_id: int, *, replace_data: bool = False,
              truncate_rows: int = 0) -> dict[str, Any]:
        result: dict[str, Any] = {"steps": [], "errors": []}
        with self.connect() as conn:
            def step(name: str, fn) -> None:
                errors_before = len(result["errors"])
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001 — собираем ошибки шага
                    result["errors"].append(f"{name}: {exc}")
                result["steps"].append({
                    "step": name,
                    "errors": len(result["errors"]) - errors_before,
                })

            q = self._q

            def log(obj: DbObject) -> None:
                storage.add_change(
                    session_id=session_id, scope="db", path=obj.qualified,
                    kind=obj.kind, original=obj.name, replaced=obj.new_name or obj.name)

            # --- фаза 1: только схемы ---
            plan_v1 = self.build_plan(conn)
            schema_plan = DbPlan([o for o in plan_v1.objects if o.kind == "schema"])

            # бэкапы определений — ДО любых DDL: PostgreSQL переписывает
            # тексты представлений/триггеров при переименованиях
            backups0: dict[tuple[str, str], str] = {}

            def collect_backups() -> None:
                with conn.cursor() as cur:
                    for kind in ("view", "matview"):
                        for o in plan_v1.by_kind(kind):
                            cur.execute("SELECT pg_get_viewdef(%s::regclass, true)",
                                        (f"{o.schema}.{o.name}",))
                            row = cur.fetchone()
                            if not row or not row[0]:
                                continue
                            ddl_word = ("MATERIALIZED VIEW" if kind == "matview"
                                        else "VIEW")
                            backups0[(kind, o.name)] = (
                                f"CREATE {ddl_word} {q(o.schema)}.{q(o.name)} AS\n{row[0]}\n"
                                + ("WITH DATA" if kind == "matview" else ""))
                    for o in plan_v1.by_kind("function"):
                        cur.execute(
                            "SELECT p.oid, pg_get_function_identity_arguments(p.oid) "
                            "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                            "WHERE n.nspname=%s AND p.proname=%s AND p.prokind IN ('f','p')",
                            (o.schema, o.name))
                        candidates = cur.fetchall()
                        want = self._strip_arg_names(o.identity_args or "")
                        target_oid = None
                        for oid, ident in candidates:
                            if self._strip_arg_names(ident) == want:
                                target_oid = oid
                                break
                        if target_oid is None:
                            if not candidates:
                                continue
                            target_oid = candidates[0][0]
                        cur.execute("SELECT pg_get_functiondef(%s)", (target_oid,))
                        row = cur.fetchone()
                        if row:
                            backups0[("function", f"{o.name}({o.identity_args})")] = row[0]
                    for o in plan_v1.by_kind("trigger"):
                        cur.execute(
                            "SELECT pg_get_triggerdef(tg.oid) FROM pg_trigger tg "
                            "WHERE tg.tgname=%s AND NOT tg.tgisinternal", (o.name,))
                        row = cur.fetchone()
                        if row:
                            backups0[("trigger", o.name)] = row[0]
            step("backups", collect_backups)

            def rename_schemas() -> None:
                with conn.cursor() as cur:
                    for o in schema_plan.by_kind("schema"):
                        cur.execute(f"ALTER SCHEMA {q(o.name)} RENAME TO {q(o.new_name)}")
                        log(o)
            step("schemas", rename_schemas)

            # --- фаза 2: всё остальное на обновлённом каталоге ---
            plan = self.build_plan(conn)
            has_renames = bool(plan.objects)
            mapping = self._rename_mapping(plan)
            # отображения схем из первой фазы — для корректных ссылок в текстах
            for o in schema_plan.objects:
                if o.new_name:
                    mapping[o.name] = o.new_name
            table_map = {o.name: o.new_name for o in plan.by_kind("table")}

            def cur_table(name: str | None) -> str:
                return table_map.get(name or "", name or "")

            # 2. таблицы
            def rename_tables() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("table"):
                        cur.execute(
                            f"ALTER TABLE {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)}")
                        log(o)
            step("tables", rename_tables)

            # 3. колонки (представления выживают — ссылки по OID/attnum)
            def rename_columns() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("column"):
                        cur.execute(
                            f"ALTER TABLE {q(o.schema)}.{q(cur_table(o.table))} "
                            f"RENAME COLUMN {q(o.name)} TO {q(o.new_name)}")
                        log(o)
            step("columns", rename_columns)

            # 5. ограничения
            def rename_constraints() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("constraint"):
                        cur.execute(
                            f"ALTER TABLE {q(o.schema)}.{q(cur_table(o.table))} "
                            f"RENAME CONSTRAINT {q(o.name)} TO {q(o.new_name)}")
                        log(o)
            step("constraints", rename_constraints)

            # 6. индексы (автоиндексы уже могли переименоваться с ограничениями)
            def rename_indexes() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("index"):
                        cur.execute(
                            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                            "WHERE n.nspname=%s AND c.relname=%s AND c.relkind IN ('i','I')",
                            (o.schema, o.name))
                        if cur.fetchone():
                            cur.execute(
                                f"ALTER INDEX {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)}")
                            log(o)
            step("indexes", rename_indexes)

            # 7. последовательности (owned переименовались автоматически)
            def rename_sequences() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("sequence"):
                        cur.execute(
                            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                            "WHERE n.nspname=%s AND c.relname=%s AND c.relkind='S'",
                            (o.schema, o.name))
                        if cur.fetchone():
                            cur.execute(
                                f"ALTER SEQUENCE {q(o.schema)}.{q(o.name)} RENAME TO {q(o.new_name)}")
                            log(o)
            step("sequences", rename_sequences)

            # 7. триггеры: только снять (освобождаем функции от зависимостей)
            def drop_triggers() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("trigger"):
                        cur.execute(
                            "SELECT tg.tgrelid::regclass::text FROM pg_trigger tg "
                            "WHERE tg.tgname=%s AND NOT tg.tgisinternal",
                            (o.name,))
                        row = cur.fetchone()
                        if not row:
                            continue
                        storage.save_pg_object_backup(
                            session_id=session_id, obj_type="trigger",
                            schema_name=o.schema,
                            name=f"{o.table or ''}.{o.name}",
                            definition=backups0.get(("trigger", o.name), ""))
                        cur.execute(f"DROP TRIGGER {q(o.name)} ON {row[0]}")
                        log(o)
            step("drop-triggers", drop_triggers)

            # 8. функции
            def rebuild_functions() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("function"):
                        fundef = backups0.get(("function", f"{o.name}({o.identity_args})"))
                        if not fundef:
                            continue
                        storage.save_pg_object_backup(
                            session_id=session_id, obj_type="function",
                            schema_name=o.schema, name=f"{o.name}({o.identity_args})",
                            definition=fundef)
                        newdef = self._anonymize_sql(fundef, mapping)
                        stripped = self._strip_arg_names(o.identity_args or "")
                        cur.execute(
                            f"DROP FUNCTION {q(o.schema)}.{q(o.name)}({stripped})")
                        cur.execute(newdef)
                        log(o)
            step("functions", rebuild_functions)

            # 9. представления — в конце: все финальные имена уже существуют
            def rebuild_views() -> None:
                with conn.cursor() as cur:
                    for kind in ("view", "matview"):
                        for o in plan.by_kind(kind):
                            ddl = backups0.get((kind, o.name))
                            if not ddl:
                                continue
                            storage.save_pg_object_backup(
                                session_id=session_id, obj_type=o.kind,
                                schema_name=o.schema, name=o.name, definition=ddl)
                            defn = ddl.split(" AS\n", 1)[1]
                            if kind == "matview":
                                defn = defn.rsplit("WITH DATA", 1)[0]
                            newdef = self._anonymize_sql(defn, mapping)
                            target = o.new_name or o.name
                            if kind == "view":
                                cur.execute(
                                    f"CREATE OR REPLACE VIEW {q(o.schema)}.{q(target)} AS\n{newdef}")
                                if o.new_name:
                                    cur.execute(f"DROP VIEW {q(o.schema)}.{q(o.name)}")
                            else:
                                cur.execute(f"DROP MATERIALIZED VIEW {q(o.schema)}.{q(o.name)}")
                                cur.execute(
                                    f"CREATE MATERIALIZED VIEW {q(o.schema)}.{q(target)} AS\n{newdef} "
                                    f"WITH DATA")
                            log(o)
            step("views", rebuild_views)

            # 10. триггеры: создать заново (таблицы и функции уже в финале)
            def create_triggers() -> None:
                with conn.cursor() as cur:
                    for o in plan.by_kind("trigger"):
                        newdef = backups0.get(("trigger", o.name))
                        if not newdef:
                            continue
                        # сначала переименуем идентификатор в сыром DDL —
                        # иначе _anonymize_sql замаскирует имя триггера внутри
                        # определения, и замена по имени не сработает
                        if o.new_name:
                            newdef = re.sub(
                                r"(?i)(CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+)"
                                + re.escape(o.name) + r"(\s+)",
                                lambda m: m.group(1) + o.new_name + m.group(2),
                                newdef, count=1)
                        newdef = self._anonymize_sql(newdef, mapping)
                        cur.execute(newdef)
                        log(o)
            step("create-triggers", create_triggers)

            # --- данные таблиц (опционально, необратимо) ---

            def truncate_tables() -> None:
                """Оставить в каждой таблице первые N строк."""
                limit = max(1, int(truncate_rows))
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT nspname FROM pg_namespace "
                        "WHERE nspname <> ALL(%s) AND nspname NOT LIKE 'pg_%%' ORDER BY 1",
                        (list(SYSTEM_SCHEMAS),))
                    schemas = [r[0] for r in cur.fetchall()]
                    cur.execute(
                        "SELECT n.nspname, c.relname, c.relkind FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = ANY(%s) AND c.relkind IN ('r','p') "
                        "AND c.relname NOT LIKE 'pg_%%' ORDER BY 1,2", (schemas,))
                    tables = cur.fetchall()
                for sch, tbl, relkind in tables:
                    with conn.cursor() as cur:
                        # партиции ограничиваются через родителя — иначе лимит
                        # применился бы к каждой партиции отдельно
                        cur.execute(
                            "SELECT 1 FROM pg_inherits WHERE inhrelid = %s::regclass",
                            (f"{sch}.{tbl}",))
                        if cur.fetchone():
                            continue
                        cur.execute(f"SELECT count(*) FROM {q(sch)}.{q(tbl)}")
                        total = cur.fetchone()[0]
                        deleted = self._truncate_relation(cur, q, sch, tbl,
                                                          relkind, limit)
                        if not deleted:
                            continue
                        storage.add_change(
                            session_id=session_id, scope="db",
                            path=f"{sch}.{tbl}", kind="truncate",
                            original=f"{total} строк",
                            replaced=f"оставлено первых {limit} строк")
            if truncate_rows and int(truncate_rows) > 0:
                step("truncate", truncate_tables)

            def replace_column_data() -> None:
                """Заменить значения переименованных колонок абстрактными."""
                with conn.cursor() as cur:
                    for o in plan.by_kind("column"):
                        tbl = cur_table(o.table)
                        col = o.new_name or o.name
                        cur.execute(
                            "SELECT data_type, udt_name, is_generated, is_identity "
                            "FROM information_schema.columns "
                            "WHERE table_schema=%s AND table_name=%s AND column_name=%s",
                            (o.schema, tbl, col))
                        row = cur.fetchone()
                        if not row:
                            continue
                        data_type, udt, is_gen, is_ident = row
                        if is_gen == "ALWAYS" or is_ident == "YES":
                            continue  # GENERATED-поля нельзя обновлять
                        expr = self._abstract_value_expr(udt)
                        cur.execute(
                            f"UPDATE {q(o.schema)}.{q(tbl)} SET {q(col)} = {expr}")
                        storage.add_change(
                            session_id=session_id, scope="db",
                            path=f"{o.schema}.{tbl}.{col}", kind="data",
                            original=f"исходные значения ({udt or data_type})",
                            replaced="абстрактные значения")
            if replace_data:
                if plan.by_kind("column"):
                    step("data-replace", replace_column_data)
                else:
                    result["steps"].append({"step": "data-replace", "errors": 0,
                                            "info": "Нет переименованных полей — "
                                                     "замена данных не требуется"})

            if not has_renames:
                result["steps"].append({"step": "plan", "errors": 0,
                                        "info": "Нет объектов для переименования"})

        return result

    # ---------- восстановление ----------

    def restore(self, storage, session_id: int | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {"steps": [], "errors": []}
        applied = [c for c in storage.list_changes(scope="db", status="applied", limit=100000)
                   if session_id is None or c["session_id"] == session_id]
        if not applied:
            return result

        groups: dict[str, list[dict]] = {}
        for c in applied:
            groups.setdefault(c["kind"], []).append(c)

        q = self._q

        with self.connect() as conn:
            def step(name: str, fn) -> None:
                errors_before = len(result["errors"])
                try:
                    fn()
                except Exception as exc:  # noqa: BLE001
                    result["errors"].append(f"{name}: {exc}")
                result["steps"].append({
                    "step": name, "errors": len(result["errors"]) - errors_before})

            backups = storage.list_pg_object_backups(session_id)

            def current_of(kind: str, original: str) -> str:
                for c in applied:
                    if c["kind"] == kind and c["original"] == original:
                        return c["replaced"]
                return original

            def original_schema(current: str) -> str:
                """Имя схемы до обезличивания (на шагах views/functions схема
                уже переименована обратно, а в бэкапах — ещё обезличенное имя)."""
                for c in applied:
                    if c["kind"] == "schema" and c["replaced"] == current:
                        return c["original"]
                return current

            def drop_triggers_back() -> None:
                """Снять обезличенные триггеры — иначе блокируют DROP FUNCTION."""
                with conn.cursor() as cur:
                    for b in backups:
                        if b["obj_type"] != "trigger":
                            continue
                        orig_name = b["name"].split(".")[-1]
                        cur_name = current_of("trigger", orig_name)
                        cur.execute(
                            "SELECT tg.tgrelid::regclass::text FROM pg_trigger tg "
                            "WHERE tg.tgname=%s AND NOT tg.tgisinternal", (cur_name,))
                        row = cur.fetchone()
                        if row:
                            cur.execute(f"DROP TRIGGER IF EXISTS {q(cur_name)} ON {row[0]}")
            step("drop-triggers", drop_triggers_back)

            def relation_current(orig: str) -> str:
                """Текущее имя родительского отношения (таблица/представление)."""
                for c in applied:
                    if c["kind"] in ("table", "view", "matview") and c["original"] == orig:
                        return c["replaced"]
                return orig

            def table_current(orig_table: str) -> str:
                return relation_current(orig_table)

            def rename_back(kind: str, ddl_tpl: str) -> None:
                """Переименовать текущее (replaced) имя обратно в оригинальное."""
                with conn.cursor() as cur:
                    for c in groups.get(kind, []):
                        parts = c["path"].split(".")
                        cur_name = c["replaced"]
                        orig = c["original"]
                        try:
                            cur.execute(ddl_tpl.format(
                                cur=q(cur_name), orig=q(orig),
                                schema=q(parts[0]),
                                table=q(parts[1]) if len(parts) > 1 else q(""),
                                cur_table=q(table_current(parts[1])) if len(parts) > 1 else q(""),
                            ))
                        except psycopg2.Error as exc:
                            result["errors"].append(f"{kind} {c['path']}: {exc}")

            step("sequences", lambda: rename_back(
                "sequence", "ALTER SEQUENCE {schema}.{cur} RENAME TO {orig}"))
            step("indexes", lambda: rename_back(
                "index", "ALTER INDEX {schema}.{cur} RENAME TO {orig}"))
            step("constraints", lambda: rename_back(
                "constraint",
                "ALTER TABLE {schema}.{cur_table} RENAME CONSTRAINT {cur} TO {orig}"))

            def columns_back() -> None:
                with conn.cursor() as cur:
                    for c in groups.get("column", []):
                        parts = c["path"].split(".")
                        if len(parts) < 3:
                            continue
                        try:
                            cur.execute(
                                f"ALTER TABLE {q(parts[0])}.{q(relation_current(parts[1]))} "
                                f"RENAME COLUMN {q(c['replaced'])} TO {q(c['original'])}")
                        except psycopg2.Error as exc:
                            result["errors"].append(f"column {c['path']}: {exc}")
            step("columns", columns_back)

            step("tables", lambda: rename_back(
                "table", "ALTER TABLE {schema}.{cur} RENAME TO {orig}"))
            step("schemas", lambda: rename_back(
                "schema", "ALTER SCHEMA {cur} RENAME TO {orig}"))

            # представления/функции — пересоздание из бэкапов
            def objects_back(types: tuple[str, ...]) -> None:
                with conn.cursor() as cur:
                    for b in backups:
                        if b["obj_type"] not in types:
                            continue
                        cur_name = current_of(b["obj_type"], b["name"])
                        schema = original_schema(b["schema_name"])
                        try:
                            ddl_word = ("MATERIALIZED VIEW" if b["obj_type"] == "matview"
                                        else "VIEW")
                            cur.execute(
                                f"DROP {ddl_word} IF EXISTS {q(schema)}.{q(cur_name)}")
                            cur.execute(b["definition"])
                        except psycopg2.Error as exc:
                            result["errors"].append(
                                f"{b['obj_type']} {b['schema_name']}.{b['name']}: {exc}")
            step("views", lambda: objects_back(("view", "matview")))

            def functions_back() -> None:
                with conn.cursor() as cur:
                    for b in backups:
                        if b["obj_type"] != "function":
                            continue
                        m = re.match(r"(.+?)\((.*)\)$", b["name"])
                        if not m:
                            continue
                        fname, ident_args = m.group(1), m.group(2)
                        cur_name = current_of("function", fname)
                        schema = original_schema(b["schema_name"])
                        try:
                            stripped = self._strip_arg_names(ident_args)
                            cur.execute(
                                f"DROP FUNCTION IF EXISTS {q(schema)}."
                                f"{q(cur_name)}({stripped})")
                            cur.execute(b["definition"])
                        except psycopg2.Error as exc:
                            result["errors"].append(f"function {b['name']}: {exc}")
            step("functions", functions_back)

            def triggers_back() -> None:
                """Создать триггеры из бэкапов (таблицы и функции уже оригинальные)."""
                with conn.cursor() as cur:
                    for b in backups:
                        if b["obj_type"] != "trigger" or not b["definition"]:
                            continue
                        try:
                            cur.execute(b["definition"])
                        except psycopg2.Error as exc:
                            result["errors"].append(f"trigger {b['name']}: {exc}")
            step("create-triggers", triggers_back)

        storage.mark_scope_restored("db", session_id)
        return result

    # ---------- выборочная отмена / повтор одного объекта ----------

    def restore_change(self, storage, change: dict) -> dict[str, Any]:
        """Отменить переименование одного объекта (applied → original) или
        повторить его (restored → replaced). Опирается на журнал и бэкапы
        определений; статус записи меняет вызывающий код."""
        undo = change["status"] == "applied"
        kind = change["kind"]
        frm = change["replaced"] if undo else change["original"]
        to = change["original"] if undo else change["replaced"]
        parts = (change["path"] or "").split(".")
        q = self._q

        changes = storage.list_changes(scope="db", limit=100000)
        backups = storage.list_pg_object_backups()

        def current_of(k: str, original: str) -> str:
            for c in changes:
                if c["kind"] == k and c["original"] == original:
                    return c["replaced"] if c["status"] == "applied" else c["original"]
            return original

        def table_current(at_apply: str) -> str:
            for c in changes:
                if c["kind"] in ("table", "view", "matview") and c["replaced"] == at_apply:
                    return c["replaced"] if c["status"] == "applied" else c["original"]
            return at_apply

        def schema_current(at_apply: str) -> str:
            for c in changes:
                if c["kind"] == "schema" and c["replaced"] == at_apply:
                    return c["replaced"] if c["status"] == "applied" else c["original"]
            return at_apply

        schema = schema_current(parts[0]) if parts else None
        backup = next((b for b in backups
                       if b["obj_type"] == kind
                       and (b["name"] == change["original"]
                            or b["name"].startswith(change["original"] + "("))), None)

        def current_mapping(exclude: str = "") -> dict[str, str]:
            """Оригинальное имя → текущее в БД (с учётом статусов записей)."""
            m: dict[str, str] = {}
            for c in changes:
                if not c["original"] or c["original"] == exclude:
                    continue
                m[c["original"]] = (c["replaced"] if c["status"] == "applied"
                                    else c["original"])
            return m

        def rewrite_refs(sql: str, mapping: dict[str, str]) -> str:
            """Заменить ссылки на объекты, не трогая строковые литералы."""
            literals: list[str] = []

            def stash(m: re.Match) -> str:
                literals.append(m.group(0))
                return f"\x00{len(literals) - 1}\x00"

            tmp = re.sub(r"'(?:[^']|'')*'", stash, sql)
            tmp = self._replace_in_sql(tmp, mapping)
            return re.sub(r"\x00(\d+)\x00",
                          lambda m: literals[int(m.group(1))], tmp)

        with self.connect() as conn:
            with conn.cursor() as cur:
                if kind == "schema":
                    cur.execute(f"ALTER SCHEMA {q(frm)} RENAME TO {q(to)}")
                elif kind in ("table", "index", "sequence"):
                    word = {"table": "TABLE", "index": "INDEX", "sequence": "SEQUENCE"}[kind]
                    cur.execute(
                        f"ALTER {word} {q(schema)}.{q(frm)} RENAME TO {q(to)}")
                elif kind == "column":
                    cur.execute(
                        f"ALTER TABLE {q(schema)}.{q(table_current(parts[1]))} "
                        f"RENAME COLUMN {q(frm)} TO {q(to)}")
                elif kind == "constraint":
                    cur.execute(
                        f"ALTER TABLE {q(schema)}.{q(table_current(parts[1]))} "
                        f"RENAME CONSTRAINT {q(frm)} TO {q(to)}")
                elif kind in ("view", "matview", "function", "trigger"):
                    if not backup:
                        raise PgError(f"Нет резервной копии определения {change['original']}")
                    if undo:
                        self._drop_object(cur, kind, schema, frm)
                        # ссылки original → текущие имена (схема ещё обезличена),
                        # собственное имя объекта не трогаем
                        ddl_out = rewrite_refs(backup["definition"],
                                               current_mapping(change["original"]))
                        cur.execute(ddl_out)
                    else:
                        # повтор: убрать оригинал, создать обезличенную версию
                        mapping = {c["original"]: c["replaced"] for c in changes
                                   if c["status"] == "applied" and c["original"]
                                   and c["replaced"]}
                        mapping[change["original"]] = change["replaced"]
                        self._drop_object(cur, kind, schema, frm)
                        if kind == "trigger":
                            newdef = re.sub(
                                r"(?i)(CREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?"
                                r"TRIGGER\s+)" + re.escape(change["original"]) + r"(\s+)",
                                lambda m: m.group(1) + change["replaced"] + m.group(2),
                                backup["definition"], count=1)
                            cur.execute(self._anonymize_sql(newdef, mapping))
                        elif kind == "function":
                            cur.execute(self._anonymize_sql(backup["definition"], mapping))
                        else:
                            ddl_text = backup["definition"]
                            defn = ddl_text.split(" AS\n", 1)
                            if len(defn) != 2:
                                raise PgError("Не удалось разобрать определение представления")
                            body = defn[1]
                            if kind == "matview":
                                body = body.rsplit("WITH DATA", 1)[0]
                            body = self._anonymize_sql(body, mapping)
                            if kind == "view":
                                cur.execute(
                                    f"CREATE OR REPLACE VIEW {q(schema)}.{q(to)} AS\n{body}")
                            else:
                                cur.execute(
                                    f"CREATE MATERIALIZED VIEW {q(schema)}.{q(to)} AS\n{body} "
                                    f"WITH DATA")
                else:
                    raise PgError(f"Выборочное восстановление для типа «{kind}» не поддержано")
        return {"ok": True, "status": "restored" if undo else "applied"}

    @staticmethod
    def _drop_object(cur, kind: str, schema: str | None, name: str) -> None:
        q = PgEngine._q
        if kind == "trigger":
            cur.execute(
                "SELECT tg.tgrelid::regclass::text FROM pg_trigger tg "
                "WHERE tg.tgname=%s AND NOT tg.tgisinternal", (name,))
            row = cur.fetchone()
            if row:
                cur.execute(f"DROP TRIGGER IF EXISTS {q(name)} ON {row[0]}")
            return
        word = {"view": "VIEW", "matview": "MATERIALIZED VIEW",
                "function": "FUNCTION"}[kind]
        if kind == "function":
            cur.execute(
                "SELECT pg_get_function_identity_arguments(p.oid) FROM pg_proc p "
                "WHERE p.pronamespace=%s::regnamespace AND p.proname=%s",
                (schema, name))
            row = cur.fetchone()
            args = row[0] if row else ""
            cur.execute(f"DROP FUNCTION IF EXISTS {q(schema)}.{q(name)}({args})")
        else:
            cur.execute(f"DROP {word} IF EXISTS {q(schema)}.{q(name)}")
