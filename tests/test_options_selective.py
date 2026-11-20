"""Тесты новой функциональности: опции комментариев/докстрингов, именованные
итерации, удаление итераций, выборочная отмена/повтор замен (код и БД)."""
from __future__ import annotations

import os
from pathlib import Path

import psycopg2
import pytest

from app.engine.codebase import CodebaseEngine, ScanOptions
from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer
from conftest import KEYWORDS, requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Опции сканирования: комментарии и докстринги
# ---------------------------------------------------------------------------

PY_SAMPLE = '''"""Модуль работы с customer в системе invoice."""


def total(customer_id):
    # считаем сумму по customer
    return customer_id  # billing note
'''


def _engine(tmp_path, code: str, options: ScanOptions) -> CodebaseEngine:
    (tmp_path / "mod.py").write_text(code, encoding="utf-8")
    return CodebaseEngine(tmp_path, KeywordSet.parse("customer, invoice, billing"),
                          NeutralNamer(), options)


def test_options_skip_comments_and_docstrings(tmp_path):
    engine = _engine(tmp_path, PY_SAMPLE, ScanOptions(
        scan_comments=False, scan_docstrings=False))
    kinds = {r.kind for p in engine.build_plan().plans for r in p.replacements}
    assert "identifier" in kinds
    assert "comment" not in kinds and "docstring" not in kinds


def test_options_remove_comment_and_docstring(tmp_path):
    engine = _engine(tmp_path, PY_SAMPLE, ScanOptions(
        scan_comments=True, scan_docstrings=True,
        remove_comments=True, remove_docstrings=True))
    scan = engine.build_plan()
    kinds = [r.kind for p in scan.plans for r in p.replacements]
    assert "comment_remove" in kinds
    assert "docstring_remove" in kinds
    # применение: комментарий и докстринг исчезают, код работает
    out = CodebaseEngine.apply_plan_to_content(
        PY_SAMPLE, scan.plans[0])
    assert "считаем сумму" not in out
    assert "Модуль работы" not in out
    assert "def total" in out


def test_options_mask_inside_when_not_removing(tmp_path):
    engine = _engine(tmp_path, PY_SAMPLE, ScanOptions(
        scan_comments=True, scan_docstrings=True,
        remove_comments=False, remove_docstrings=False))
    scan = engine.build_plan()
    out = CodebaseEngine.apply_plan_to_content(PY_SAMPLE, scan.plans[0])
    assert "customer" not in out.lower() or "billing" not in out.lower()
    # комментарий на месте (замаскирован, не удалён)
    assert "note" in out


# ---------------------------------------------------------------------------
# Итерации и выборочная отмена через API
# ---------------------------------------------------------------------------

def test_session_label_and_selective_code_restore(client, sample_repo):
    p = client.post("/api/projects", json={"name": "Итерации", "root_dir": str(sample_repo)})
    slug = p.json()["slug"]
    scan = client.post(f"/api/projects/{slug}/code/scan",
                       json={"keywords": KEYWORDS}).json()
    applied = client.post(f"/api/projects/{slug}/code/apply",
                          json={"keywords": scan["plan_id"],
                                "label": "Первая итерация"}).json()
    assert applied["applied_replacements"] > 0

    # сессия создана с именем
    sess = client.get(f"/api/projects/{slug}/sessions").json()["sessions"]
    assert sess[0]["label"] == "Первая итерация"
    assert sess[0]["changes_active"] == applied["applied_changes"]

    # выборочная отмена одной записи
    changes = client.get(f"/api/projects/{slug}/changes?scope=code").json()["items"]
    target = changes[0]
    res = client.post(f"/api/projects/{slug}/changes/{target['id']}/restore")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "restored"
    again = client.get(f"/api/projects/{slug}/changes/{target['id']}").json()
    # повторное применение той же записи
    res = client.post(f"/api/projects/{slug}/changes/{target['id']}/restore")
    assert res.json()["status"] == "applied"

    # итерацию с активными заменами удалить нельзя
    res = client.delete(f"/api/projects/{slug}/sessions/{sess[0]['id']}")
    assert res.status_code == 400

    # полное восстановление — теперь удаление возможно
    client.post(f"/api/projects/{slug}/code/restore")
    res = client.delete(f"/api/projects/{slug}/sessions/{sess[0]['id']}")
    assert res.status_code == 200
    sess2 = client.get(f"/api/projects/{slug}/sessions").json()["sessions"]
    assert all(s["id"] != sess[0]["id"] for s in sess2)


def test_search_settings_roundtrip(client, sample_repo):
    p = client.post("/api/projects", json={"name": "Настройки", "root_dir": str(sample_repo)})
    slug = p.json()["slug"]
    res = client.put(f"/api/projects/{slug}/search-settings", json={
        "keywords": KEYWORDS,
        "search_mode": "full",
        "semantic": "биллинг энергокомпании",
        "check_comments": True, "check_docstrings": False,
        "remove_comments": True, "remove_docstrings": False,
    })
    assert res.status_code == 200
    cfg = client.get(f"/api/projects/{slug}/config").json()
    assert cfg["search_mode"] == "full"
    assert cfg["semantic_prompt"] == "биллинг энергокомпании"
    assert cfg["check_docstrings"] is False
    assert cfg["remove_comments"] is True


def test_semantic_mode_requires_ai(client, sample_repo, monkeypatch):
    """Режим «по смыслу» без настроенного ИИ должен отказать понятной ошибкой."""
    from app.api import routes
    monkeypatch.setattr(routes, "load_settings",
                        lambda: {"ai": {}, "storage_pg": {}})
    p = client.post("/api/projects", json={"name": "Смысл", "root_dir": str(sample_repo)})
    slug = p.json()["slug"]
    res = client.post(f"/api/projects/{slug}/code/scan",
                      json={"keywords": "", "search_mode": "semantic",
                            "semantic": "персональные данные"})
    assert res.status_code == 400
    assert "ИИ" in res.json()["detail"]


# ---------------------------------------------------------------------------
# Выборочная отмена в PostgreSQL
# ---------------------------------------------------------------------------

DB = "anonym_test_selective"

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


def _params(dbname: str):
    from app.engine.pgdb import PgConnectionParams
    return PgConnectionParams(
        host=os.environ.get("PGHOST", "localhost"),
        port=int(os.environ.get("PGPORT", "5432")),
        dbname=dbname,
        user=os.environ.get("PGUSER", "postgres"),
        password=os.environ.get("PGPASSWORD", ""),
    )


@pytest.fixture()
def pg_selective(manager):
    """Живая БД атомной тематики без финального restore."""
    admin = psycopg2.connect(dbname="postgres", connect_timeout=10,
                             host=_params("postgres").host, port=_params("postgres").port,
                             user=_params("postgres").user,
                             password=_params("postgres").password)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (DB,))
        if cur.fetchone():
            cur.execute(f'DROP DATABASE "{DB}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{DB}"')
    admin.close()
    conn = psycopg2.connect(dbname=DB, connect_timeout=10,
                            host=_params(DB).host, port=_params(DB).port,
                            user=_params(DB).user, password=_params(DB).password)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        cur.execute(TRIGGER_SQL)
    conn.close()

    from app.engine.keywords import KeywordSet
    from app.engine.namer import NeutralNamer
    from app.engine.pgdb import PgEngine
    engine = PgEngine(_params(DB), KeywordSet.parse("reactor, assembly"), NeutralNamer())
    yield engine
    admin = psycopg2.connect(dbname="postgres", connect_timeout=10,
                             host=_params("postgres").host, port=_params("postgres").port,
                             user=_params("postgres").user,
                             password=_params("postgres").password)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'DROP DATABASE "{DB}" WITH (FORCE)')
    admin.close()


def test_db_selective_restore(pg_selective, manager):
    storage_proj = manager.create_project("PG-выборочно", "x")
    storage = manager.storage_for(storage_proj["slug"])
    engine = pg_selective

    def tables():
        with engine.connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema NOT LIKE 'pg_%' "
                            "AND table_schema <> 'information_schema' ORDER BY 1")
                return [r[0] for r in cur.fetchall()]

    sid = storage.create_session("db", "apply", "итерация-1")
    result = engine.apply(storage, sid)
    storage.finish_session(sid, "done" if not result["errors"] else "error", result)
    assert not result["errors"], result["errors"]
    assert "reactor_units" not in tables()      # переименовано

    # выборочная отмена одной таблицы
    changes = storage.list_changes(scope="db", limit=100000)
    tbl = next(c for c in changes if c["kind"] == "table"
               and c["original"] == "reactor_units")
    res = engine.restore_change(storage, tbl)
    assert res["status"] == "restored"
    storage.set_change_status(tbl["id"], "restored")
    assert "reactor_units" in tables()

    # повторное применение той же записи (свежий статус из журнала)
    tbl = storage.get_change(tbl["id"])
    res = engine.restore_change(storage, tbl)
    assert res["status"] == "applied"
    storage.set_change_status(tbl["id"], "applied")
    assert "reactor_units" not in tables()

    # выборочная отмена функции (пересоздание из бэкапа со ссылками на текущие имена)
    changes = storage.list_changes(scope="db", limit=100000)
    fn = next(c for c in changes if c["kind"] == "function"
              and c["original"] == "get_reactor_power")
    res = engine.restore_change(storage, fn)
    assert res["status"] == "restored"
    with engine.connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT sch_1.get_reactor_power(1)")
            assert cur.fetchone()[0] is not None

    # и полное восстановление завершается без ошибок
    sid = storage.create_session("db", "restore")
    result = engine.restore(storage)
    storage.finish_session(sid, "done" if not result["errors"] else "error", result)
    assert not result["errors"], result["errors"]
    assert "reactor_units" in tables()
    storage.close()
