"""REST API сервиса обезличивания."""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from ..ai import AiError, AiManagerClient
from ..engine.codebase import CodebaseEngine, ScanOptions, ScanResult
from ..engine.dbcompare import compare_databases
from ..engine.keywords import KeywordSet
from ..engine.manual import ManualEngine, ManualPlan, ManualRule
from ..engine.namer import NeutralNamer
from ..engine.pgdb import PgConnectionParams, PgEngine, PgError
from ..engine.report import report_bytes
from ..settings import load_settings, save_settings
from ..storage import ProjectManager, StorageError

router = APIRouter(prefix="/api")

# Кэш планов сканирования (односеансовый контур — одна копия сервиса)
_plan_cache: dict[str, ScanResult] = {}

# Кэш предпросмотров ручных правок: применение — только по показанному плану
_manual_cache: dict[str, ManualPlan] = {}

_manager_cache: dict[str, ProjectManager] = {}


def get_manager() -> ProjectManager:
    """Менеджер проектов с текущими параметрами PostgreSQL (из настроек)."""
    params = load_settings().get("storage_pg", {})
    key = repr(sorted(params.items()))
    if key not in _manager_cache:
        _manager_cache.clear()
        _manager_cache[key] = ProjectManager(params)
    return _manager_cache[key]


def get_ai_client() -> AiManagerClient:
    ai = load_settings().get("ai", {})
    return AiManagerClient(ai.get("url", ""), ai.get("password", ""),
                           ai.get("model", ""))


# ---------------------------------------------------------------------------
# Режимы поиска и параметры сканирования
# ---------------------------------------------------------------------------

SEARCH_MODES = ("keywords", "semantic", "full")


def _resolve_keywords(body: SearchSettingsBody, storage) -> KeywordSet:
    """Эффективный набор терминов по режиму поиска.

    keywords — только ключевые слова;
    semantic — только термины от ИИ по смысловому описанию;
    full — ключевые слова + термины ИИ.
    """
    mode = body.search_mode if body.search_mode in SEARCH_MODES else "keywords"
    keywords_text = body.keywords.strip() or storage.get_meta("keywords", "")
    semantic = body.semantic.strip() or storage.get_meta("semantic_prompt", "")
    if mode == "keywords":
        kw = KeywordSet.parse(keywords_text)
        if not kw:
            raise HTTPException(400, "Список ключевых слов пуст")
        return kw
    if not semantic:
        raise HTTPException(400, "Заполните смысловое описание (режим «по смыслу»)")
    if mode == "full" and not keywords_text:
        raise HTTPException(400, "Укажите ключевые слова (полноценный режим)")
    ai = load_settings().get("ai", {})
    if not ai.get("url"):
        raise HTTPException(400, "ИИ не настроен: задайте URL в «Параметрах поиска»")
    existing = KeywordSet.parse(keywords_text).as_list() if mode == "full" else []
    try:
        terms = AiManagerClient(ai.get("url", ""), ai.get("password", ""),
                                ai.get("model", "")).expand_terms(
                                    semantic, existing,
                                    limit=max(1, min(int(body.ai_term_count), 100)),
                                    timeout=2400)
    except AiError as exc:
        raise HTTPException(400, f"ИИ недоступен: {exc}") from exc
    if not terms:
        raise HTTPException(400, "ИИ не предложил терминов — уточните описание")
    return KeywordSet.parse(existing + terms) if mode == "full" else KeywordSet.parse(terms)


def _scan_options(body: SearchSettingsBody) -> ScanOptions:
    return ScanOptions(
        scan_comments=body.check_comments,
        scan_docstrings=body.check_docstrings,
        remove_comments=body.remove_comments,
        remove_docstrings=body.remove_docstrings,
    )


def _save_search_settings(storage, body: SearchSettingsBody) -> None:
    storage.set_meta("keywords", body.keywords.strip())
    storage.set_meta("search_mode", body.search_mode)
    storage.set_meta("semantic_prompt", body.semantic.strip())
    storage.set_meta("check_comments", "1" if body.check_comments else "0")
    storage.set_meta("check_docstrings", "1" if body.check_docstrings else "0")
    storage.set_meta("remove_comments", "1" if body.remove_comments else "0")
    storage.set_meta("remove_docstrings", "1" if body.remove_docstrings else "0")
    storage.set_meta("ai_term_count", str(max(1, min(int(body.ai_term_count), 100))))


# ---------------------------------------------------------------------------
# Схемы запросов
# ---------------------------------------------------------------------------


class ProjectCreate(BaseModel):
    name: str
    root_dir: str


class KeywordsBody(BaseModel):
    keywords: str = ""


class SearchSettingsBody(BaseModel):
    """Параметры поиска: ключевые слова, режим, смысловое описание, опции
    комментариев и докстрингов."""
    keywords: str = ""
    search_mode: str = "keywords"        # keywords | semantic | full
    semantic: str = ""
    check_comments: bool = True
    check_docstrings: bool = True
    remove_comments: bool = False
    remove_docstrings: bool = False
    ai_term_count: int = 10              # сколько терминов предложит ИИ (1–100)


class ScanBody(SearchSettingsBody):
    """Тело запроса сканирования: настройки поиска + необязательное имя итерации."""
    label: str = ""


class DbConnectionBody(BaseModel):
    host: str = "localhost"
    port: int = 5432
    dbname: str = "postgres"
    user: str = "postgres"
    password: str = ""


class DbApplyBody(DbConnectionBody):
    label: str = ""
    replace_data: bool = False      # абстрактные значения в переименованных полях
    truncate_rows: int = 0          # > 0 — усечь каждую таблицу до первых N строк


class DbCompareBody(BaseModel):
    """Два подключения для контроля изменений БД: оригинал и изменённая."""
    original: DbConnectionBody
    modified: DbConnectionBody


class AiSettingsBody(BaseModel):
    url: str = ""
    password: str = ""
    model: str = ""


class SemanticBody(BaseModel):
    semantic: str = ""
    existing: str = ""
    count: int = 10


class ScanResponse(BaseModel):
    plan_id: str
    root: str
    files_scanned: int
    files_matched: int
    total_replacements: int
    files: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Настройки сервиса и ИИ
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_settings() -> dict:
    """Настройки без секретов (пароли маскируются)."""
    settings = load_settings()
    safe = {
        "storage_pg": {**settings.get("storage_pg", {}),
                       "password": "***" if settings.get("storage_pg", {}).get("password") else ""},
        "ai": {**settings.get("ai", {}),
               "password": "***" if settings.get("ai", {}).get("password") else ""},
    }
    return safe


@router.put("/settings")
def put_settings(body: dict) -> dict:
    allowed = {"storage_pg": {"host", "port", "user", "password"},
               "ai": {"url", "password", "model"}}
    patch: dict[str, dict[str, Any]] = {}
    for section, values in body.items():
        if section not in allowed or not isinstance(values, dict):
            continue
        clean = {k: v for k, v in values.items() if k in allowed[section]}
        if section == "storage_pg" and "port" in clean:
            try:
                clean["port"] = int(clean["port"])
            except (TypeError, ValueError):
                clean.pop("port")
        patch[section] = clean
    save_settings(patch)
    return {"saved": True}


@router.post("/settings/storage-pg/test")
def test_storage_pg(body: dict) -> dict:
    params = {k: body.get(k, v) for k, v in
              load_settings().get("storage_pg", {}).items()}
    for key in ("host", "port", "user", "password"):
        if key in body:
            params[key] = body[key]
    try:
        return ProjectManager(params).check_connection()
    except StorageError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/ai/test")
def test_ai(body: AiSettingsBody | None = None) -> dict:
    """Реальная проверка ИИ: запрос к активной (или указанной) модели.

    Возвращает, какая модель ответила, за какое время и что ответила."""
    saved = load_settings().get("ai", {})
    url = body.url if body and body.url else saved.get("url", "")
    password = body.password if body and body.password else saved.get("password", "")
    model = body.model if body and body.model else saved.get("model", "")
    client = AiManagerClient(url, password, model)
    try:
        models = client.list_models()
        probe = client.probe(timeout=1800)
    except AiError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "models": models[:50], "count": len(models), **probe}


@router.post("/projects/{slug}/ai/expand")
def ai_expand(slug: str, body: SemanticBody) -> dict:
    _project_or_404(slug)
    semantic = body.semantic.strip()
    if not semantic:
        raise HTTPException(400, "Смысловое описание пусто")
    existing = KeywordSet.parse(body.existing).as_list()
    try:
        terms = get_ai_client().expand_terms(
            semantic, existing, limit=max(1, min(int(body.count), 100)))
    except AiError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"terms": terms}


# ---------------------------------------------------------------------------
# Проекты
# ---------------------------------------------------------------------------


def _project_or_404(slug: str) -> dict:
    project = get_manager().get_project(slug)
    if not project:
        raise HTTPException(404, f"Проект '{slug}' не найден")
    return project


def _storage(slug: str):
    _project_or_404(slug)
    return get_manager().storage_for(slug)


@router.get("/projects")
def list_projects() -> dict:
    projects = get_manager().list_projects()
    for p in projects:
        try:
            storage = get_manager().storage_for(p["slug"])
            p["changes_total"] = storage.count_changes()
            p["keywords"] = storage.get_meta("keywords", "")
            p["dbname"] = p.get("dbname", "")
            p["active_changes_code"] = storage.count_changes(scope="code", status="applied")
            p["active_changes_db"] = storage.count_changes(scope="db", status="applied")
            storage.close()
        except Exception:  # noqa: BLE001
            p["changes_total"] = -1
    return {"projects": projects}


@router.post("/projects")
def create_project(body: ProjectCreate) -> dict:
    try:
        return get_manager().create_project(body.name, body.root_dir)
    except StorageError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/projects/{slug}")
def delete_project(slug: str) -> dict:
    if not get_manager().delete_project(slug):
        raise HTTPException(404, "Проект не найден")
    return {"deleted": slug}


@router.get("/projects/{slug}/config")
def project_config(slug: str) -> dict:
    storage = _storage(slug)
    try:
        return {
            "slug": slug,
            "root_dir": storage.get_meta("root_dir"),
            "keywords": storage.get_meta("keywords", ""),
            "search_mode": storage.get_meta("search_mode", "keywords"),
            "semantic_prompt": storage.get_meta("semantic_prompt", ""),
            "check_comments": storage.get_meta("check_comments", "1") == "1",
            "check_docstrings": storage.get_meta("check_docstrings", "1") == "1",
            "remove_comments": storage.get_meta("remove_comments", "0") == "1",
            "remove_docstrings": storage.get_meta("remove_docstrings", "0") == "1",
            "ai_term_count": int(storage.get_meta("ai_term_count", "10")),
            "db_host": storage.get_meta("db_host", "localhost"),
            "db_port": int(storage.get_meta("db_port", "5432")),
            "db_name": storage.get_meta("db_name", "postgres"),
            "db_user": storage.get_meta("db_user", "postgres"),
            "db_ok": storage.get_meta("db_ok", "") == "1",
        }
    finally:
        storage.close()


@router.put("/projects/{slug}/search-settings")
def save_search_settings(slug: str, body: SearchSettingsBody) -> dict:
    storage = _storage(slug)
    try:
        _save_search_settings(storage, body)
        return {"saved": True}
    finally:
        storage.close()


@router.put("/projects/{slug}/keywords")
def save_keywords(slug: str, body: KeywordsBody) -> dict:
    storage = _storage(slug)
    try:
        storage.set_meta("keywords", body.keywords)
        return {"saved": True}
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# Кодовая база
# ---------------------------------------------------------------------------


def _scan_result_to_response(scan: ScanResult) -> ScanResponse:
    plan_id = uuid.uuid4().hex[:12]
    _plan_cache[plan_id] = scan
    files = [
        {
            "path": p.path,
            "language": p.language,
            "replacements": [
                {"kind": r.kind, "old": r.old, "new": r.new, "line": r.line}
                for r in p.replacements
            ],
        }
        for p in scan.plans
    ]
    return ScanResponse(
        plan_id=plan_id,
        root=scan.root,
        files_scanned=scan.files_scanned,
        files_matched=scan.files_matched,
        total_replacements=scan.total_replacements,
        files=files,
    )


@router.post("/projects/{slug}/code/scan")
def code_scan(slug: str, body: ScanBody) -> ScanResponse:
    project = _project_or_404(slug)
    storage = _storage(slug)
    try:
        _save_search_settings(storage, body)
        keywords = _resolve_keywords(body, storage)
    finally:
        storage.close()
    engine = CodebaseEngine(project["root_dir"], keywords, NeutralNamer(),
                            _scan_options(body))
    scan = engine.build_plan()
    return _scan_result_to_response(scan)


@router.post("/projects/{slug}/code/apply")
def code_apply(slug: str, body: ScanBody) -> dict:
    # body.keywords здесь — plan_id (обратная совместимость)
    plan_id = getattr(body, "plan_id", "") or body.keywords
    scan = _plan_cache.pop(plan_id, None)
    if scan is None:
        raise HTTPException(400, "План не найден или устарел — выполните сканирование заново")
    storage = _storage(slug)
    try:
        session_id = storage.create_session("code", "apply", body.label)
        engine = CodebaseEngine(scan.root, KeywordSet.parse("placeholder"))
        engine.namer = NeutralNamer()  # замены уже посчитаны в плане
        result = engine.apply(scan, storage, session_id)
        storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
        return {"session_id": session_id, **result}
    finally:
        storage.close()


@router.post("/projects/{slug}/code/restore")
def code_restore(slug: str) -> dict:
    """Полное фрагментарное восстановление: повторный поиск обезличенных
    имён в текущих файлах и возврат оригиналов (правки проекта сохраняются)."""
    project = _project_or_404(slug)
    storage = _storage(slug)
    try:
        session_id = storage.create_session("code", "restore")
        engine = CodebaseEngine(project["root_dir"], KeywordSet.parse("placeholder"))
        result = engine.restore_all(storage)
        storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
        return {"session_id": session_id, **result}
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# Ручные правки
# ---------------------------------------------------------------------------


class ManualRuleBody(BaseModel):
    """Одна правка: где искать, что найти и на что заменить."""
    target: str                 # путь, каталог или маска; несколько — через «;»
    find: str
    replace: str = ""
    regex: bool = False
    case_sensitive: bool = False
    whole_words: bool = False


class ManualPreviewBody(BaseModel):
    rules: list[ManualRuleBody]


class ManualApplyBody(BaseModel):
    preview_id: str
    label: str = ""


@router.get("/projects/{slug}/files")
def project_files(slug: str, q: str = "", limit: int = 1000) -> dict:
    """Файлы проекта — подсказка для поля «Файл, каталог или маска»."""
    project = _project_or_404(slug)
    files = ManualEngine(project["root_dir"]).project_files()
    if q:
        needle = q.lower()
        files = [f for f in files if needle in f.lower()]
    return {"root": project["root_dir"], "total": len(files),
            "files": files[:max(1, min(limit, 5000))]}


@router.post("/projects/{slug}/manual/preview")
def manual_preview(slug: str, body: ManualPreviewBody) -> dict:
    """Предпросмотр ручных правок: файлы, число замен, примеры строк, предупреждения."""
    project = _project_or_404(slug)
    if not body.rules:
        raise HTTPException(400, "Список правок пуст")
    try:
        plan = ManualEngine(project["root_dir"]).build_plan(
            [ManualRule(**rule.dict()) for rule in body.rules])
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    preview_id = uuid.uuid4().hex[:12]
    _manual_cache[preview_id] = plan
    return {"preview_id": preview_id, "root": plan.root, "total": plan.total,
            "files": [f.to_dict() for f in plan.files], "errors": plan.errors}


@router.post("/projects/{slug}/manual/apply")
def manual_apply(slug: str, body: ManualApplyBody) -> dict:
    """Применить правки показанного предпросмотра: файлы переписываются,
    каждая изменённая строка попадает в журнал."""
    project = _project_or_404(slug)
    plan = _manual_cache.pop(body.preview_id, None)
    if plan is None:
        raise HTTPException(400, "Предпросмотр не найден или устарел — нажмите «Проверить» заново")
    if Path(plan.root) != Path(project["root_dir"]).resolve():
        raise HTTPException(400, "Предпросмотр относится к другому проекту — нажмите «Проверить» заново")
    storage = _storage(slug)
    try:
        session_id = storage.create_session("code", "manual", body.label)
        result = ManualEngine(plan.root).apply(plan, storage, session_id)
        storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
        return {"session_id": session_id, **result}
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# PostgreSQL (обезличиваемая база)
# ---------------------------------------------------------------------------


@router.post("/projects/{slug}/db/test")
def db_test(slug: str, body: DbConnectionBody) -> dict:
    storage = _storage(slug)
    try:
        result = PgEngine(PgConnectionParams.from_dict(body.dict()),
                          KeywordSet.parse("x")).test_connection()
        # подключение подтверждено — фиксируем параметры и разблокируем вкладку БД
        storage.set_meta("db_host", body.host)
        storage.set_meta("db_port", str(body.port))
        storage.set_meta("db_name", body.dbname)
        storage.set_meta("db_user", body.user)
        storage.set_meta("db_ok", "1")
        return {"ok": True, **result}
    except PgError as exc:
        storage.set_meta("db_ok", "0")
        raise HTTPException(400, str(exc)) from exc
    finally:
        storage.close()


@router.post("/projects/{slug}/db/scan")
def db_scan(slug: str, body: DbConnectionBody, keywords: str = "",
            mode: str = "", semantic: str = "") -> dict:
    storage = _storage(slug)
    try:
        if keywords or mode:
            # прямое указание терминов/режима (API, e2e)
            settings = SearchSettingsBody(
                keywords=storage.get_meta("keywords", ""),
                search_mode=mode or "keywords",
                semantic=semantic)
        else:
            settings = SearchSettingsBody(
                keywords=storage.get_meta("keywords", ""),
                search_mode=storage.get_meta("search_mode", "keywords"),
                semantic=storage.get_meta("semantic_prompt", ""),
                ai_term_count=int(storage.get_meta("ai_term_count", "10")))
        keywords_set = _resolve_keywords(settings, storage)
        storage.set_meta("db_host", body.host)
        storage.set_meta("db_port", str(body.port))
        storage.set_meta("db_name", body.dbname)
        storage.set_meta("db_user", body.user)
    finally:
        storage.close()
    engine = PgEngine(PgConnectionParams.from_dict(body.dict()), keywords_set)
    try:
        with engine.connect() as conn:
            plan = engine.build_plan(conn)
    except PgError as exc:
        raise HTTPException(400, str(exc)) from exc
    groups: dict[str, list[dict[str, Any]]] = {}
    for o in plan.objects:
        groups.setdefault(o.kind, []).append({
            "qualified": o.qualified, "original": o.name, "new": o.new_name,
        })
    return {
        "total": len(plan.objects),
        "groups": groups,
        "ddl": plan.ddl_preview(),
    }


@router.post("/projects/{slug}/db/apply")
def db_apply(slug: str, body: DbApplyBody) -> dict:
    storage = _storage(slug)
    try:
        settings = SearchSettingsBody(
            keywords=storage.get_meta("keywords", ""),
            search_mode=storage.get_meta("search_mode", "keywords"),
            semantic=storage.get_meta("semantic_prompt", ""),
            ai_term_count=int(storage.get_meta("ai_term_count", "10")))
        keywords = _resolve_keywords(settings, storage)
        engine = PgEngine(PgConnectionParams.from_dict(body.dict()), keywords)
        session_id = storage.create_session("db", "apply", body.label)
        try:
            result = engine.apply(
                storage, session_id,
                replace_data=body.replace_data,
                truncate_rows=max(0, min(int(body.truncate_rows), 1000000)))
        except PgError as exc:
            storage.finish_session(session_id, "error", {"error": str(exc)})
            raise HTTPException(400, str(exc)) from exc
        storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
        return {"session_id": session_id, **result}
    finally:
        storage.close()


@router.post("/projects/{slug}/db/restore")
def db_restore(slug: str, body: DbConnectionBody) -> dict:
    storage = _storage(slug)
    try:
        engine = PgEngine(PgConnectionParams.from_dict(body.dict()), KeywordSet.parse("x"))
        session_id = storage.create_session("db", "restore")
        try:
            result = engine.restore(storage)
        except PgError as exc:
            storage.finish_session(session_id, "error", {"error": str(exc)})
            raise HTTPException(400, str(exc)) from exc
        storage.finish_session(session_id, "done" if not result["errors"] else "error", result)
        return {"session_id": session_id, **result}
    finally:
        storage.close()


@router.post("/projects/{slug}/db/compare")
def db_compare(slug: str, body: DbCompareBody) -> dict:
    """Контроль изменений БД: сравнение схем оригинальной и изменённой баз."""
    storage = _storage(slug)
    try:
        result = compare_databases(
            PgConnectionParams.from_dict(body.original.dict()),
            PgConnectionParams.from_dict(body.modified.dict()))
        total = result["total"]
        if not any(total.values()):
            result["message"] = "Различий не найдено — схемы идентичны"
        return result
    except PgError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# Журнал и сессии
# ---------------------------------------------------------------------------


@router.get("/projects/{slug}/changes")
def list_changes(slug: str, scope: str | None = None, status: str | None = None,
                 limit: int = 500, offset: int = 0) -> dict:
    storage = _storage(slug)
    try:
        items = storage.list_changes(scope=scope, status=status, limit=limit, offset=offset)
        total = storage.count_changes(scope=scope, status=status)
        return {"total": total, "items": items}
    finally:
        storage.close()


@router.get("/projects/{slug}/sessions")
def list_sessions(slug: str) -> dict:
    storage = _storage(slug)
    try:
        return {"sessions": storage.list_sessions()}
    finally:
        storage.close()


@router.get("/projects/{slug}/report")
def download_report(slug: str) -> Response:
    """Отчёт о расхождениях (журнал изменений) в формате DOCX:
    две части — кодовая база и БД, с итерациями, датами и заменами."""
    project = _project_or_404(slug)
    storage = _storage(slug)
    try:
        sessions = storage.list_sessions(limit=10000)
        changes = storage.list_changes(limit=1000000)
    finally:
        storage.close()
    content = report_bytes(project, sessions, changes)
    # имя файла может быть кириллическим (слаг проекта) — заголовки только
    # latin-1, поэтому ASCII-вариант плюс UTF-8 форма по RFC 5987
    ascii_slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).strip("-") or "project"
    utf8_name = quote(f"report_{slug}.docx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument"
                   ".wordprocessingml.document",
        headers={
            "Content-Disposition":
                f'attachment; filename="report_{ascii_slug}.docx"; '
                f"filename*=UTF-8''{utf8_name}",
        },
    )


@router.delete("/projects/{slug}/sessions/{session_id}")
def delete_session(slug: str, session_id: int) -> dict:
    """Удалить итерацию вместе с записями журнала (только если все её
    замены уже восстановлены — иначе восстановление станет невозможно)."""
    storage = _storage(slug)
    try:
        try:
            storage.delete_session(session_id)
        except StorageError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"deleted": session_id}
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# Выборочная отмена / повтор отдельных замен
# ---------------------------------------------------------------------------


@router.post("/projects/{slug}/changes/{change_id}/restore")
def restore_code_change(slug: str, change_id: int) -> dict:
    """Отменить применённую замену в файле или повторить восстановленную."""
    project = _project_or_404(slug)
    storage = _storage(slug)
    try:
        change = storage.get_change(change_id)
        if not change:
            raise HTTPException(404, "Запись журнала не найдена")
        if change["scope"] != "code":
            raise HTTPException(400, "Запись не относится к кодовой базе")
        engine = CodebaseEngine(project["root_dir"], KeywordSet.parse("placeholder"))
        try:
            result = engine.restore_change(change)
        except (OSError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        # статус — всем связанным записям того же фрагмента в файле
        linked = storage.set_fragment_status(
            scope="code", path=change["path"],
            original=change["original"], replaced=change["replaced"],
            status=result["status"])
        return {**result, "linked": linked}
    finally:
        storage.close()


@router.post("/projects/{slug}/db/changes/{change_id}/restore")
def restore_db_change(slug: str, change_id: int, body: DbConnectionBody) -> dict:
    """Отменить переименование одного объекта БД или повторить его."""
    storage = _storage(slug)
    try:
        change = storage.get_change(change_id)
        if not change:
            raise HTTPException(404, "Запись журнала не найдена")
        if change["scope"] != "db":
            raise HTTPException(400, "Запись не относится к базе данных")
        engine = PgEngine(PgConnectionParams.from_dict(body.dict()),
                          KeywordSet.parse(storage.get_meta("keywords", "") or "x"))
        try:
            result = engine.restore_change(storage, change)
        except PgError as exc:
            raise HTTPException(400, str(exc)) from exc
        storage.set_change_status(change_id, result["status"])
        return result
    finally:
        storage.close()
