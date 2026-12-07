"""Общие фикстуры тестов."""
from __future__ import annotations

import os
import shutil
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# секреты и параметры подключения — из .env (см. .env.example);
# реальные переменные окружения имеют приоритет
load_dotenv(PROJECT_ROOT / ".env")

DEMO_SOURCE = PROJECT_ROOT / "test_projects"


def pg_params() -> dict:
    return {
        "host": os.environ.get("PGHOST", "localhost"),
        "port": int(os.environ.get("PGPORT", "5432")),
        "user": os.environ.get("PGUSER", "postgres"),
        "password": os.environ.get("PGPASSWORD", ""),
    }


def _pg_available() -> bool:
    try:
        conn = psycopg2.connect(dbname="postgres", connect_timeout=5, **pg_params())
        conn.close()
        return True
    except psycopg2.Error:
        return False


PG_AVAILABLE = _pg_available()
requires_pg = pytest.mark.skipif(not PG_AVAILABLE, reason="нет доступа к PostgreSQL (PGPASSWORD)")


@pytest.fixture()
def sample_repo(tmp_path: Path) -> Path:
    """Копия демо-репозиториев (Python-бэкенд + JS-фронтенд) во временной папке."""
    target = tmp_path / "target_project"
    target.mkdir()
    for repo in sorted(p.name for p in DEMO_SOURCE.iterdir() if p.is_dir()):
        shutil.copytree(DEMO_SOURCE / repo, target / repo)
    return target


@pytest.fixture()
def manager(monkeypatch):
    """ProjectManager на изолированной служебной базе PostgreSQL."""
    if not PG_AVAILABLE:
        pytest.skip("нет доступа к PostgreSQL (PGPASSWORD)")
    from app.api import routes
    from app.storage import ProjectManager

    svc = f"anontest_svc_{uuid.uuid4().hex[:8]}"
    m = ProjectManager(pg_params(), service_db=svc, db_prefix="anontest_")
    monkeypatch.setattr(routes, "get_manager", lambda: m)
    yield m
    for p in m.list_projects():
        m.delete_project(p["slug"])
    admin = psycopg2.connect(dbname="postgres", **pg_params())
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{svc}" WITH (FORCE)')
    admin.close()


@pytest.fixture()
def client(manager):
    """TestClient FastAPI с тестовым хранилищем PostgreSQL."""
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


class FakeStorage:
    """Журнал в памяти: применение и восстановление замен без PostgreSQL."""

    def __init__(self):
        self.changes: list[dict] = []
        self.backups: list[tuple[str, str]] = []
        self._next = 0

    def save_file_backup(self, path: str, content: str, session_id: int,
                         encoding: str = "") -> None:
        self.backups.append((path, content, encoding))

    def get_file_backup_source(self, path: str) -> str:
        for p, _, enc in reversed(self.backups):
            if p == path:
                return enc
        return ""

    def add_change(self, *, session_id: int, scope: str, path: str, kind: str,
                   original: str, replaced: str, line: int | None = None,
                   occurrences: int = 1) -> int:
        self._next += 1
        self.changes.append({
            "id": self._next, "session_id": session_id, "scope": scope, "path": path,
            "kind": kind, "original": original, "replaced": replaced, "line": line,
            "occurrences": occurrences, "status": "applied"})
        return self._next

    def list_changes(self, *, scope: str | None = None, status: str | None = None,
                     limit: int = 500, offset: int = 0) -> list[dict]:
        items = [c for c in self.changes
                 if (not scope or c["scope"] == scope)
                 and (not status or c["status"] == status)]
        return items[offset:offset + limit]

    def mark_changes_restored(self, change_ids: list[int]) -> int:
        done = [c for c in self.changes
                if c["id"] in change_ids and c["status"] == "applied"]
        for c in done:
            c["status"] = "restored"
        return len(done)


@pytest.fixture()
def fake_storage() -> FakeStorage:
    return FakeStorage()


KEYWORDS = "order, personnel, bonus"
