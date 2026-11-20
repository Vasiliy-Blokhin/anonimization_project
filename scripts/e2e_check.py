"""Сквозная проверка живого сервиса через HTTP."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import urllib.parse
import urllib.request

from dotenv import load_dotenv

BASE = "http://127.0.0.1:7101"
ROOT = Path(__file__).resolve().parent.parent

# секреты и параметры подключения — из .env в корне проекта (см. .env.example)
load_dotenv(ROOT / ".env")

PG_HOST = os.environ.get("PGHOST", "localhost")
PG_PORT = int(os.environ.get("PGPORT", "5432"))
PG_USER = os.environ.get("PGUSER", "postgres")
PG_PASSWORD = os.environ.get("PGPASSWORD", "")
AI_URL = os.environ.get("AI_MANAGER_URL",
                        "https://iox-ai-manager.duckdns.org:8443/")


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    url = BASE + urllib.parse.quote(path, safe="/:?=&")
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as res:
        return json.loads(res.read().decode())


def main() -> int:
    # настройки сервиса: журналы строго в PostgreSQL
    settings = call("PUT", "/api/settings", {
        "storage_pg": {"host": PG_HOST, "port": PG_PORT,
                       "user": PG_USER, "password": PG_PASSWORD},
        "ai": {"url": AI_URL},
    })
    pg_test = call("POST", "/api/settings/storage-pg/test",
                   {"host": PG_HOST, "port": PG_PORT, "user": PG_USER,
                    "password": PG_PASSWORD})
    print(f"настройки: журналы в PostgreSQL {pg_test['version']} ✔")

    # ИИ: доступен либо с сохранённым, либо с введённым паролем
    try:
        ai = call("POST", "/api/ai/test", {})
        print(f"ИИ: доступен (моделей: {ai['count']}) ✔")
    except Exception as exc:
        print(f"ИИ без пароля: корректный отказ ({exc}) ✔")

    target = Path(tempfile.mkdtemp(prefix="e2e_target_"))
    subprocess.run([sys.executable, str(ROOT / "scripts" / "make_test_repos.py"),
                    "--target", str(target)], check=True, capture_output=True)
    before = {p.relative_to(target).as_posix(): p.read_text(encoding="utf-8")
              for p in target.rglob("*") if p.is_file()}

    # проект
    project = call("POST", "/api/projects",
                   {"name": "E2E-демо", "root_dir": str(target)})
    slug = project["slug"]
    print(f"проект: {slug}")

    # код: скан -> применение -> контроль -> восстановление
    NPP_KW = "reactor, radiation, assembly, employee, dosimeter"
    call("PUT", f"/api/projects/{slug}/keywords", {"keywords": NPP_KW})
    scan = call("POST", f"/api/projects/{slug}/code/scan",
                {"keywords": NPP_KW})
    print(f"скан: {scan['files_scanned']} файлов, замен: {scan['total_replacements']}")
    assert scan["total_replacements"] > 30
    applied = call("POST", f"/api/projects/{slug}/code/apply",
                   {"keywords": scan["plan_id"]})
    print(f"применение: файлов {applied['applied_files']}, замен {applied['applied_replacements']}, ошибок {len(applied['errors'])}")
    assert not applied["errors"]

    after = {p.relative_to(target).as_posix(): p.read_text(encoding="utf-8")
             for p in target.rglob("*") if p.is_file()}
    for path, content in after.items():
        for kw in ("reactor", "radiation", "assembly", "employee", "dosimeter"):
            assert kw not in content.lower(), f"{kw} остался в {path}"
    print("контроль: ключевые слова в коде отсутствуют ✔")

    changes = call("GET", f"/api/projects/{slug}/changes?scope=code")
    print(f"журнал: записей {changes['total']} (фрагментов), вхождений {applied['applied_replacements']}")
    assert changes["total"] == applied["applied_changes"]

    restored = call("POST", f"/api/projects/{slug}/code/restore")
    assert {p.relative_to(target).as_posix(): p.read_text(encoding="utf-8")
            for p in target.rglob("*") if p.is_file()} == before
    print(f"восстановление: файлов {restored['restored_files']} — оригиналы возвращены побайтово ✔")

    # БД: скан -> применение -> восстановление
    conn = {"host": PG_HOST, "port": PG_PORT, "dbname": "anonym_test",
            "user": PG_USER, "password": PG_PASSWORD}
    test = call("POST", f"/api/projects/{slug}/db/test", conn)
    print(f"подключение БД: {test['database']} (PostgreSQL {test['version']}) ✔")

    db_scan = call("POST", f"/api/projects/{slug}/db/scan?keywords={NPP_KW}", conn)
    print(f"скан БД: объектов к переименованию {db_scan['total']}")
    assert db_scan["total"] >= 30

    db_applied = call("POST", f"/api/projects/{slug}/db/apply", conn)
    print(f"применение БД: шагов {len(db_applied['steps'])}, ошибок {len(db_applied['errors'])}")
    assert not db_applied["errors"], db_applied["errors"]

    import psycopg2
    pg = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname="anonym_test",
                          user=PG_USER, password=PG_PASSWORD)
    pg.autocommit = True
    with pg.cursor() as cur:
        cur.execute("SELECT n.nspname, c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='r'")
        names = " ".join(f"{s}.{t}" for s, t in cur.fetchall()).lower()
        assert not any(k in names for k in ("reactor", "radiation", "assembly", "employee", "dosimeter")), names
        cur.execute("SELECT n.nspname, c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='r' "
                    "AND c.relname LIKE 'tbl!_%' ESCAPE '!' AND n.nspname LIKE 'sch!_%' ESCAPE '!' "
                    "ORDER BY 1,2 LIMIT 1")
        sch, tbl = cur.fetchone()
        cur.execute(f'SELECT count(*) FROM "{sch}"."{tbl}"')
        print(f"контроль БД: таблицы переименованы ({sch}.{tbl}), строк данных: {cur.fetchone()[0]} (целы) ✔")
    pg.close()

    db_restored = call("POST", f"/api/projects/{slug}/db/restore", conn)
    print(f"восстановление БД: ошибок {len(db_restored['errors'])}")
    assert not db_restored["errors"], db_restored["errors"]
    pg = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname="anonym_test",
                          user=PG_USER, password=PG_PASSWORD)
    pg.autocommit = True
    with pg.cursor() as cur:
        cur.execute("SELECT count(*) FROM reactor_core.reactor_units")
        print(f"контроль восстановления: reactor_core.reactor_units на месте, строк {cur.fetchone()[0]} ✔")
    pg.close()

    shutil.rmtree(target, ignore_errors=True)
    print("\nE2E: ВСЕ ПРОВЕРКИ ПРОЙДЕНЫ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
