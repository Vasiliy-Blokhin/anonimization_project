"""Хранение журналов строго в PostgreSQL.

Реестр проектов — в служебной базе ``anonimization_service`` (таблица
``projects``). Каждому проекту — отдельная база ``anon_<slug>`` с таблицами
журнала: замены, сессии, резервные копии файлов и определений объектов БД.

Параметры подключения к PostgreSQL задаются в настройках сервиса
(``storage/service_settings.json``, см. ``app.settings``) — веб-вкладка
«Проекты».
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras

SERVICE_DB = "anonimization_service"
DB_PREFIX = "anon_"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id BIGSERIAL PRIMARY KEY,
    scope TEXT NOT NULL,
    mode TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    stats TEXT NOT NULL DEFAULT '{}',
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS changes (
    id BIGSERIAL PRIMARY KEY,
    session_id BIGINT NOT NULL,
    scope TEXT NOT NULL,
    path TEXT,
    kind TEXT NOT NULL,
    original TEXT NOT NULL,
    replaced TEXT NOT NULL,
    line INTEGER,
    occurrences INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'applied',
    created_at TEXT NOT NULL,
    restored_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_changes_scope ON changes(scope, status);
CREATE INDEX IF NOT EXISTS idx_changes_session ON changes(session_id);
CREATE TABLE IF NOT EXISTS file_backups (
    id BIGSERIAL PRIMARY KEY,
    session_id BIGINT NOT NULL,
    path TEXT NOT NULL,
    content TEXT NOT NULL,
    encoding TEXT NOT NULL DEFAULT '',
    UNIQUE(session_id, path)
);
CREATE TABLE IF NOT EXISTS pg_object_backups (
    id BIGSERIAL PRIMARY KEY,
    session_id BIGINT NOT NULL,
    obj_type TEXT NOT NULL,
    schema_name TEXT NOT NULL,
    name TEXT NOT NULL,
    definition TEXT NOT NULL,
    UNIQUE(session_id, obj_type, schema_name, name)
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StorageError(Exception):
    pass


def _db_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class ProjectStorage:
    """Журнал одного проекта — отдельная база PostgreSQL."""

    def __init__(self, params: dict, dbname: str):
        self.dbname = dbname
        try:
            self._conn = psycopg2.connect(
                host=params.get("host", "localhost"),
                port=int(params.get("port", 5432)),
                dbname=dbname,
                user=params.get("user", "postgres"),
                password=params.get("password", ""),
                connect_timeout=10,
            )
        except psycopg2.Error as exc:
            raise StorageError(f"Нет подключения к БД журнала {dbname}: {exc}") from exc
        self._conn.autocommit = True
        self._lock = threading.Lock()
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(SCHEMA)
                # миграция: колонка label у сессий (итерации)
                cur.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS "
                            "label TEXT NOT NULL DEFAULT ''")
                # миграция: число вхождений фрагмента (связанные одинаковые значения)
                cur.execute("ALTER TABLE changes ADD COLUMN IF NOT EXISTS "
                            "occurrences INTEGER NOT NULL DEFAULT 1")
                # миграция: кодировка/BOM/переносы строк исходника в бэкапе
                cur.execute("ALTER TABLE file_backups ADD COLUMN IF NOT EXISTS "
                            "encoding TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _dicts(self, cur) -> list[dict[str, Any]]:
        return [dict(r) for r in cur.fetchall()]

    # ---------- настройки ----------

    def set_meta(self, key: str, value: str) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO meta(key,value) VALUES(%s,%s) "
                "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (key, value))

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT value FROM meta WHERE key=%s", (key,))
            row = cur.fetchone()
        return row[0] if row else default

    # ---------- сессии (итерации) ----------

    def create_session(self, scope: str, mode: str, label: str = "") -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sessions(scope,mode,label,status,started_at) "
                "VALUES(%s,%s,%s,'running',%s) RETURNING id",
                (scope, mode, label.strip(), utcnow()))
            return int(cur.fetchone()[0])

    def finish_session(self, session_id: int, status: str, stats: dict | None = None) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE sessions SET status=%s, finished_at=%s, stats=%s WHERE id=%s",
                (status, utcnow(), json.dumps(stats or {}, ensure_ascii=False), session_id))

    def list_sessions(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self._conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT s.*, "
                "(SELECT COUNT(*) FROM changes c WHERE c.session_id=s.id) AS changes_total, "
                "(SELECT COUNT(*) FROM changes c WHERE c.session_id=s.id "
                "  AND c.status='applied') AS changes_active "
                "FROM sessions s ORDER BY s.id DESC LIMIT %s", (limit,))
            return self._dicts(cur)

    def delete_session(self, session_id: int) -> None:
        """Удалить итерацию вместе с её записями журнала и бэкапами.

        Допустимо только если ни одна её замена не находится в статусе
        «применено» — иначе восстановление станет невозможным.
        """
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM changes WHERE session_id=%s AND status='applied'",
                (session_id,))
            if int(cur.fetchone()[0]):
                raise StorageError(
                    "Итерация содержит применённые изменения — сначала восстановите их")
            cur.execute("DELETE FROM file_backups WHERE session_id=%s", (session_id,))
            cur.execute("DELETE FROM pg_object_backups WHERE session_id=%s", (session_id,))
            cur.execute("DELETE FROM changes WHERE session_id=%s", (session_id,))
            cur.execute("DELETE FROM sessions WHERE id=%s", (session_id,))

    # ---------- журнал замен ----------

    def add_change(self, *, session_id: int, scope: str, path: str | None,
                   kind: str, original: str, replaced: str,
                   line: int | None = None, occurrences: int = 1) -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO changes(session_id,scope,path,kind,original,replaced,line,"
                "occurrences,status,created_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'applied',%s) RETURNING id",
                (session_id, scope, path, kind, original, replaced, line,
                 max(1, int(occurrences)), utcnow()))
            return int(cur.fetchone()[0])

    def list_changes(self, *, scope: str | None = None, status: str | None = None,
                     limit: int = 500, offset: int = 0) -> list[dict[str, Any]]:
        sql = ("SELECT id, session_id, scope, path, kind, original, replaced, line, "
               "occurrences, status, created_at, restored_at FROM changes")
        cond, params = [], []
        if scope:
            cond.append("scope=%s")
            params.append(scope)
        if status:
            cond.append("status=%s")
            params.append(status)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id DESC LIMIT %s OFFSET %s"
        params += [limit, offset]
        with self._lock, self._conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return self._dicts(cur)

    def count_changes(self, *, scope: str | None = None, status: str | None = None) -> int:
        sql = "SELECT COUNT(*) FROM changes"
        cond, params = [], []
        if scope:
            cond.append("scope=%s")
            params.append(scope)
        if status:
            cond.append("status=%s")
            params.append(status)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(sql, params)
            return int(cur.fetchone()[0])

    def mark_scope_restored(self, scope: str, session_id: int | None = None) -> int:
        sql = ("UPDATE changes SET status='restored', restored_at=%s "
               "WHERE scope=%s AND status='applied'")
        params: list[Any] = [utcnow(), scope]
        if session_id is not None:
            sql += " AND session_id=%s"
            params.append(session_id)
        with self._lock, self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def get_change(self, change_id: int) -> dict[str, Any] | None:
        with self._lock, self._conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM changes WHERE id=%s", (change_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def set_change_status(self, change_id: int, status: str) -> None:
        """Выборочно пометить запись применённой/восстановленной."""
        restored_at = utcnow() if status == "restored" else None
        with self._lock, self._conn.cursor() as cur:
            cur.execute("UPDATE changes SET status=%s, restored_at=%s WHERE id=%s",
                        (status, restored_at, change_id))

    def set_fragment_status(self, *, scope: str, path: str, original: str,
                            replaced: str, status: str) -> int:
        """Пометить все связанные записи одного фрагмента файла.

        Фрагмент идентифицируется парой (original, replaced) в пределах пути:
        одинаковые значения в файле — одна логическая замена, поэтому отмена
        или повтор любой из записей касаются всех вхождений сразу.
        """
        restored_at = utcnow() if status == "restored" else None
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE changes SET status=%s, restored_at=%s "
                "WHERE scope=%s AND path=%s AND original=%s AND replaced=%s",
                (status, restored_at, scope, path, original, replaced))
            return int(cur.rowcount)

    def mark_changes_restored(self, change_ids: list[int]) -> int:
        """Массово перевести записи в статус «восстановлено»."""
        if not change_ids:
            return 0
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE changes SET status='restored', restored_at=%s "
                "WHERE id = ANY(%s) AND status='applied'",
                (utcnow(), list(change_ids)))
            return int(cur.rowcount)

    # ---------- резервные копии ----------

    def save_file_backup(self, path: str, content: str, session_id: int,
                         encoding: str = "") -> None:
        """Резервная копия исходника. encoding — сериализованный TextSource
        (кодировка/BOM/переносы), чтобы восстановление записало файл в его
        исходной кодировке, а не в пере-детектированной."""
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO file_backups(session_id,path,content,encoding) "
                "VALUES(%s,%s,%s,%s) "
                "ON CONFLICT (session_id,path) DO UPDATE SET "
                "content=EXCLUDED.content, encoding=EXCLUDED.encoding",
                (session_id, path, content, encoding))

    def list_file_backups(self, session_id: int | None = None) -> list[tuple[str, str]]:
        sql = "SELECT path, content FROM file_backups"
        params: tuple = ()
        if session_id is not None:
            sql += " WHERE session_id=%s"
            params = (session_id,)
        sql += " ORDER BY path"
        with self._lock, self._conn.cursor() as cur:
            cur.execute(sql, params)
            return [(r[0], r[1]) for r in cur.fetchall()]

    def get_file_backup_source(self, path: str) -> str:
        """Сериализованный TextSource (кодировка/BOM/переносы) последнего
        бэкапа файла; '' — нет записи (используется пере-детект)."""
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT encoding FROM file_backups WHERE path=%s "
                "ORDER BY id DESC LIMIT 1", (path,))
            row = cur.fetchone()
            return row[0] if row else ""

    def save_pg_object_backup(self, *, session_id: int, obj_type: str,
                              schema_name: str, name: str, definition: str) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO pg_object_backups(session_id,obj_type,schema_name,name,"
                "definition) VALUES(%s,%s,%s,%s,%s) "
                "ON CONFLICT (session_id,obj_type,schema_name,name) "
                "DO UPDATE SET definition=EXCLUDED.definition",
                (session_id, obj_type, schema_name, name, definition))

    def list_pg_object_backups(self, session_id: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM pg_object_backups"
        params: tuple = ()
        if session_id is not None:
            sql += " WHERE session_id=%s"
            params = (session_id,)
        sql += " ORDER BY id"
        with self._lock, self._conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return self._dicts(cur)


# ---------------------------------------------------------------------------
# Реестр проектов (служебная база PostgreSQL)
# ---------------------------------------------------------------------------


def _slugify(name: str) -> str:
    base = re.sub(r"[^\w\-]+", "-", name.strip().lower(), flags=re.UNICODE).strip("-")
    return base or "project"


def db_name_for(slug: str, prefix: str = DB_PREFIX) -> str:
    """Имя базы проекта: только ASCII, нижний регистр, с префиксом."""
    ascii_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).lower().strip("-") or "project"
    return (prefix + ascii_slug)[:60]


class ProjectManager:
    """Реестр проектов и фабрика хранилищ (всё в PostgreSQL)."""

    def __init__(self, params: dict | None = None,
                 service_db: str = SERVICE_DB, db_prefix: str = DB_PREFIX):
        self.params = params or {}
        self.service_db = service_db
        self.db_prefix = db_prefix

    def _connect(self, dbname: str):
        return psycopg2.connect(
            host=self.params.get("host", "localhost"),
            port=int(self.params.get("port", 5432)),
            dbname=dbname,
            user=self.params.get("user", "postgres"),
            password=self.params.get("password", ""),
            connect_timeout=10,
        )

    def check_connection(self) -> dict[str, Any]:
        try:
            conn = self._connect("postgres")
        except psycopg2.Error as exc:
            raise StorageError(f"Нет подключения к PostgreSQL: {exc}") from exc
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT current_setting('server_version')")
            version = cur.fetchone()[0]
        conn.close()
        return {"ok": True, "version": version}

    def _ensure_service_db(self) -> None:
        conn = self._connect("postgres")
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (self.service_db,))
            if not cur.fetchone():
                cur.execute(f"CREATE DATABASE {_db_ident(self.service_db)}")
        conn.close()
        conn = self._connect(self.service_db)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS projects ("
                "slug TEXT PRIMARY KEY, name TEXT NOT NULL, root_dir TEXT NOT NULL, "
                "dbname TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.close()

    def list_projects(self) -> list[dict[str, Any]]:
        self._ensure_service_db()
        conn = self._connect(self.service_db)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM projects ORDER BY created_at")
                return [dict(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def get_project(self, slug: str) -> dict[str, Any] | None:
        for p in self.list_projects():
            if p["slug"] == slug:
                return p
        return None

    def create_project(self, name: str, root_dir: str) -> dict[str, Any]:
        name = name.strip()
        if not name:
            raise ValueError("Название проекта не может быть пустым")
        if not root_dir.strip():
            raise ValueError("Не указана корневая папка проекта")
        root = Path(root_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)

        self._ensure_service_db()
        existing = {p["slug"] for p in self.list_projects()}
        slug = _slugify(name)
        unique, n = slug, 1
        while unique in existing:
            n += 1
            unique = f"{slug}-{n}"
        dbname = db_name_for(unique, self.db_prefix)
        conn = self._connect("postgres")
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (dbname,))
            if cur.fetchone():
                cur.execute(f"DROP DATABASE {_db_ident(dbname)} WITH (FORCE)")
            cur.execute(f"CREATE DATABASE {_db_ident(dbname)}")
        conn.close()

        project = {"slug": unique, "name": name, "root_dir": str(root),
                   "dbname": dbname, "created_at": utcnow()}
        conn = self._connect(self.service_db)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO projects(slug,name,root_dir,dbname,created_at) "
                "VALUES(%s,%s,%s,%s,%s)",
                (unique, name, str(root), dbname, project["created_at"]))
        conn.close()

        storage = self.storage_for(unique)
        storage.set_meta("project_name", name)
        storage.set_meta("root_dir", str(root))
        storage.close()
        return project

    def delete_project(self, slug: str) -> bool:
        project = self.get_project(slug)
        if not project:
            return False
        conn = self._connect(self.service_db)
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("DELETE FROM projects WHERE slug=%s", (slug,))
        conn.close()
        conn = self._connect("postgres")
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s",
                        (project["dbname"],))
            if cur.fetchone():
                cur.execute(f"DROP DATABASE {_db_ident(project['dbname'])} WITH (FORCE)")
        conn.close()
        return True

    def dbname_for(self, slug: str) -> str:
        project = self.get_project(slug)
        return project["dbname"] if project else db_name_for(slug, self.db_prefix)

    def storage_for(self, slug: str) -> ProjectStorage:
        project = self.get_project(slug)
        if not project:
            raise StorageError(f"Проект '{slug}' не найден")
        return ProjectStorage(self.params, project["dbname"])
