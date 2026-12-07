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


def test_manual_edits_flow(client, tmp_path):
    src = tmp_path / "src" / "a.py"
    src.parent.mkdir()
    src.write_text("клиент = 1\nx = 2\n", encoding="utf-8")
    p = _create_project(client, tmp_path, name="API-ручные")
    slug = p["slug"]

    res = client.get(f"/api/projects/{slug}/files")
    assert res.status_code == 200 and res.json()["files"] == ["src/a.py"]

    res = client.post(f"/api/projects/{slug}/manual/preview", json={"rules": [
        {"target": "src", "find": "клиент", "replace": "заказчик", "whole_words": True}]})
    assert res.status_code == 200, res.text
    preview = res.json()
    assert preview["total"] == 1
    assert preview["files"][0]["path"] == "src/a.py"
    assert preview["files"][0]["samples"][0]["line"] == 1

    # применение — только по показанному предпросмотру и только один раз
    assert client.post(f"/api/projects/{slug}/manual/apply",
                       json={"preview_id": "nope"}).status_code == 400
    res = client.post(f"/api/projects/{slug}/manual/apply",
                      json={"preview_id": preview["preview_id"], "label": "Ручная"})
    assert res.status_code == 200, res.text
    applied = res.json()
    assert (applied["applied_files"], applied["applied_changes"]) == (1, 1)
    assert not applied["errors"]
    assert client.post(f"/api/projects/{slug}/manual/apply",
                       json={"preview_id": preview["preview_id"]}).status_code == 400
    assert src.read_text("utf-8") == "заказчик = 1\nx = 2\n"

    changes = client.get(f"/api/projects/{slug}/changes?scope=code").json()["items"]
    manual = [c for c in changes if c["kind"] == "manual"]
    assert len(manual) == 1 and manual[0]["occurrences"] == 1
    sessions = client.get(f"/api/projects/{slug}/sessions").json()["sessions"]
    assert (sessions[0]["mode"], sessions[0]["label"]) == ("manual", "Ручная")

    # отмена и повтор — как у автоматических замен
    res = client.post(f"/api/projects/{slug}/changes/{manual[0]['id']}/restore")
    assert res.status_code == 200 and res.json()["status"] == "restored"
    assert src.read_text("utf-8") == "клиент = 1\nx = 2\n"
    client.post(f"/api/projects/{slug}/changes/{manual[0]['id']}/restore")
    assert src.read_text("utf-8") == "заказчик = 1\nx = 2\n"

    # некорректные правки
    assert client.post(f"/api/projects/{slug}/manual/preview",
                       json={"rules": []}).status_code == 400
    res = client.post(f"/api/projects/{slug}/manual/preview", json={"rules": [
        {"target": "src", "find": "(", "replace": "", "regex": True}]})
    assert res.status_code == 400 and "Некорректное" in res.json()["detail"]


def test_exclude_dirs_flow(client, sample_repo):
    """Исключённые каталоги: сохранение, выдача в config и списке проектов."""
    p = _create_project(client, sample_repo)
    slug = p["slug"]

    res = client.put(f"/api/projects/{slug}/exclude-dirs",
                     json={"dirs": ["vendor", "  src/gen/.. ", "", "vendor"]})
    assert res.status_code == 200
    assert res.json()["dirs"] == ["vendor", "src/gen"]  # дубли и «..» отфильтрованы

    cfg = client.get(f"/api/projects/{slug}/config").json()
    assert cfg["exclude_dirs"] == ["vendor", "src/gen"]

    projects = client.get("/api/projects").json()["projects"]
    item = next(x for x in projects if x["slug"] == slug)
    assert item["exclude_dirs"] == ["vendor", "src/gen"]

    # очистка
    res = client.put(f"/api/projects/{slug}/exclude-dirs", json={"dirs": []})
    assert res.json()["dirs"] == []
    assert client.get(f"/api/projects/{slug}/config").json()["exclude_dirs"] == []


def test_gitignore_toggle_flow(client, tmp_path):
    """Галочка «учитывать .gitignore»: хранение, выдача, сброс — без PG-сканов."""
    (tmp_path / ".gitignore").write_text("vendor/\n", encoding="utf-8")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "v.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("order = 2\n", encoding="utf-8")

    p = _create_project(client, tmp_path)
    slug = p["slug"]

    # по умолчанию gitignore учитывается
    cfg = client.get(f"/api/projects/{slug}/config").json()
    assert cfg["use_gitignore"] is True

    # выключаем вместе со списком исключений
    res = client.put(f"/api/projects/{slug}/exclude-dirs",
                     json={"dirs": [], "use_gitignore": False})
    assert res.status_code == 200 and res.json()["use_gitignore"] is False
    cfg = client.get(f"/api/projects/{slug}/config").json()
    assert cfg["use_gitignore"] is False

    # скан видит vendor/v.py при выключенном gitignore
    scan = client.post(f"/api/projects/{slug}/code/scan",
                       json={"keywords": "order"}).json()
    got = {f["path"] for f in scan["files"]}
    assert "vendor/v.py" in got and "b.py" in got

    # включаем обратно — vendor исчезает из результатов
    res = client.put(f"/api/projects/{slug}/exclude-dirs",
                     json={"dirs": [], "use_gitignore": True})
    assert res.json()["use_gitignore"] is True
    scan = client.post(f"/api/projects/{slug}/code/scan",
                       json={"keywords": "order"}).json()
    got = {f["path"] for f in scan["files"]}
    assert "vendor/v.py" not in got and "b.py" in got


def test_code_flow_cyrillic(client, tmp_path):
    original = 'заказ_клиента = "Заказные"\n# заказного\n'
    (tmp_path / "Заказ.py").write_text(original, encoding="utf-8")
    p = _create_project(client, tmp_path, name="API-кириллица")
    slug = p["slug"]

    res = client.post(f"/api/projects/{slug}/code/scan", json={"keywords": "заказ"})
    assert res.status_code == 200, res.text
    scan = res.json()
    assert scan["total_replacements"] == 3 and scan["files"][0]["path"] == "Заказ.py"

    res = client.post(f"/api/projects/{slug}/code/apply", json={"keywords": scan["plan_id"]})
    assert res.status_code == 200 and not res.json()["errors"], res.text
    assert "еактор" not in (tmp_path / "Заказ.py").read_text("utf-8").lower()

    res = client.post(f"/api/projects/{slug}/code/restore")
    assert res.status_code == 200 and not res.json()["errors"]
    assert (tmp_path / "Заказ.py").read_text("utf-8") == original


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


def test_discrepancy_report_docx(client, sample_repo):
    """Отчёт о расхождениях: docx из двух частей (код и БД) с итерациями."""
    import io

    from docx import Document

    p = _create_project(client, sample_repo, name="Отчёт-тест")
    slug = p["slug"]

    res = client.post(f"/api/projects/{slug}/code/scan", json={"keywords": KEYWORDS})
    assert res.status_code == 200, res.text
    plan_id = res.json()["plan_id"]
    res = client.post(f"/api/projects/{slug}/code/apply", json={"keywords": plan_id})
    assert res.status_code == 200, res.text

    res = client.get(f"/api/projects/{slug}/report")
    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert res.content[:2] == b"PK"  # docx — zip-архив

    text = "\n".join(par.text for par in Document(io.BytesIO(res.content)).paragraphs)
    assert "Отчёт о расхождениях" in text
    assert "Часть 1. Кодовая база" in text
    assert "Часть 2. База данных" in text
    assert "Наименование проекта: Отчёт-тест" in text
    assert "Итерация №" in text
    assert "Итераций нет." in text  # в части про БД итераций не было
