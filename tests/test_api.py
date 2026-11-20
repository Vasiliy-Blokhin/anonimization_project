"""Интеграционные тесты REST API."""
from __future__ import annotations

import os

from conftest import KEYWORDS, requires_pg

pytestmark = requires_pg

# параметры подключения для roundtrip-теста настроек — из .env / окружения
# (загружается в conftest.py); fallback'и повторяют прежние тестовые значения
_AI_URL = os.environ.get("AI_MANAGER_URL", "http://ai:8443")
_AI_PASSWORD = os.environ.get("AI_MANAGER_PASSWORD", "secret")
_PG_HOST = os.environ.get("PGHOST", "pg")
_PG_PORT = int(os.environ.get("PGPORT", "5444"))
_PG_USER = os.environ.get("PGUSER", "u")
_PG_PASSWORD = os.environ.get("PGPASSWORD", "pw")


def _create_project(client, sample_repo, name="API-тест"):
    res = client.post("/api/projects", json={"name": name, "root_dir": str(sample_repo)})
    assert res.status_code == 200, res.text
    return res.json()


def test_projects_crud(client, sample_repo):
    p = _create_project(client, sample_repo)
    assert p["slug"] and p["dbname"].startswith("anontest_")
    res = client.get("/api/projects")
    assert any(x["slug"] == p["slug"] for x in res.json()["projects"])
    res = client.delete(f"/api/projects/{p['slug']}")
    assert res.status_code == 200


def test_code_flow(client, sample_repo):
    p = _create_project(client, sample_repo)
    slug = p["slug"]

    res = client.put(f"/api/projects/{slug}/keywords", json={"keywords": KEYWORDS})
    assert res.status_code == 200

    res = client.post(f"/api/projects/{slug}/code/scan", json={"keywords": KEYWORDS})
    assert res.status_code == 200, res.text
    scan = res.json()
    assert scan["total_replacements"] > 30
    plan_id = scan["plan_id"]

    res = client.post(f"/api/projects/{slug}/code/apply", json={"keywords": plan_id})
    assert res.status_code == 200, res.text
    applied = res.json()
    assert applied["applied_files"] == scan["files_matched"]

    # повторный скан — ключевых слов не осталось
    res = client.post(f"/api/projects/{slug}/code/scan", json={"keywords": KEYWORDS})
    assert res.json()["total_replacements"] == 0

    # журнал: одна запись на уникальный фрагмент файла
    res = client.get(f"/api/projects/{slug}/changes?scope=code")
    data = res.json()
    assert data["total"] == applied["applied_changes"]

    # восстановление
    res = client.post(f"/api/projects/{slug}/code/restore")
    assert res.status_code == 200
    assert res.json()["restored_files"] == scan["files_matched"]

    res = client.get(f"/api/projects/{slug}/changes?scope=code&status=applied")
    assert res.json()["total"] == 0


def test_scan_requires_keywords(client, sample_repo):
    p = _create_project(client, sample_repo)
    res = client.post(f"/api/projects/{p['slug']}/code/scan", json={"keywords": "  "})
    assert res.status_code == 400


def test_apply_without_plan(client, sample_repo):
    p = _create_project(client, sample_repo)
    res = client.post(f"/api/projects/{p['slug']}/code/apply", json={"keywords": "no-such-plan"})
    assert res.status_code == 400


def test_unknown_project(client):
    assert client.get("/api/projects/nope/config").status_code == 404
    assert client.post("/api/projects/nope/code/restore").status_code == 404


def test_instruction_endpoint(client):
    res = client.get("/api/instruction")
    assert res.status_code == 200
    assert "Обезличиван" in res.text or "обезличиван" in res.text


def test_index_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "Обезличивание" in res.text


def test_settings_roundtrip(client, monkeypatch, tmp_path):
    from app import settings as settings_module
    monkeypatch.setattr(settings_module, "SETTINGS_PATH", tmp_path / "s.json")

    res = client.put("/api/settings", json={
        "ai": {"url": _AI_URL, "password": _AI_PASSWORD, "model": "m1"},
        "storage_pg": {"host": _PG_HOST, "port": _PG_PORT,
                       "user": _PG_USER, "password": _PG_PASSWORD},
    })
    assert res.status_code == 200

    res = client.get("/api/settings")
    s = res.json()
    assert s["ai"]["url"] == _AI_URL
    assert s["ai"]["password"] == "***"          # секрет замаскирован
    assert s["storage_pg"]["host"] == _PG_HOST
    assert s["storage_pg"]["port"] == _PG_PORT
    assert s["storage_pg"]["password"] == "***"
