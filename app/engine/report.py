"""Отчёт о расхождениях (журнал изменений) в формате DOCX.

Документ состоит из двух частей — кодовая база и база данных. В каждой
указывается наименование проекта, итерации, даты их изменений и сами
изменения (что и на что заменено).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from docx import Document

# человекочитаемые названия видов записей журнала
KIND_LABELS = {
    # кодовая база
    "identifier": "идентификатор", "string": "строка", "comment": "комментарий",
    "comment_remove": "комментарий", "docstring": "докстринг",
    "docstring_remove": "докстринг", "endpoint": "эндпоинт",
    "manual": "ручная правка", "manual_delete": "удалённая строка",
    # база данных
    "schema": "схема", "table": "таблица", "view": "представление",
    "matview": "матпредставление", "column": "поле", "sequence": "последовательность",
    "index": "индекс", "constraint": "ограничение", "trigger": "триггер",
    "function": "функция", "type": "тип", "data": "данные поля",
    "truncate": "сокращение строк",
}

MODE_LABELS = {"apply": "замены", "restore": "восстановление", "manual": "ручные правки"}
STATUS_LABELS = {"applied": "применено", "restored": "восстановлено"}

SCOPE_ORDER = ("code", "db")
SCOPE_TITLES = {"code": "Часть 1. Кодовая база", "db": "Часть 2. База данных"}

# шапка таблицы изменений одной итерации
_TABLE_HEADER = ("Объект", "Тип", "Было", "Стало", "Кол-во", "Статус", "Дата изменения")


def _fmt_dt(value: str | None) -> str:
    """ISO-строка из журнала → «ДД.ММ.ГГГГ ЧЧ:ММ:СС»."""
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(value).strftime("%d.%m.%Y %H:%M:%S")
    except ValueError:
        return value


def _cell_text(value: str | None, empty: str = "") -> str:
    value = (value or "").strip()
    return value if value else empty


def _add_change_table(doc: Document, items: list[dict[str, Any]]) -> None:
    """Таблица изменений одной итерации."""
    table = doc.add_table(rows=1, cols=len(_TABLE_HEADER))
    table.style = "Table Grid"
    for cell, text in zip(table.rows[0].cells, _TABLE_HEADER):
        cell.text = text
    for c in items:
        row = table.add_row().cells
        row[0].text = _cell_text(c.get("path"))
        row[1].text = KIND_LABELS.get(c.get("kind", ""), c.get("kind", ""))
        row[2].text = _cell_text(c.get("original"), empty="—")
        # пустое «стало» = значение удалено
        row[3].text = _cell_text(c.get("replaced"), empty="(удалено)")
        row[4].text = str(c.get("occurrences", 1))
        row[5].text = STATUS_LABELS.get(c.get("status", ""), c.get("status", ""))
        row[6].text = _fmt_dt(c.get("created_at"))


def build_report(project: dict[str, Any], sessions: list[dict[str, Any]],
                 changes: list[dict[str, Any]]) -> Document:
    """Собрать документ Word по журналу проекта.

    project — карточка проекта (name, root_dir);
    sessions — итерации журнала; changes — записи журнала.
    """
    doc = Document()

    by_session: dict[int, list[dict[str, Any]]] = {}
    for c in changes:
        by_session.setdefault(c["session_id"], []).append(c)

    doc.add_heading("Отчёт о расхождениях", level=0)
    doc.add_paragraph(f"Наименование проекта: {project.get('name', '')}")
    root = (project.get("root_dir") or "").strip()
    if root:
        doc.add_paragraph(f"Папка проекта: {root}")
    doc.add_paragraph(f"Отчёт сформирован: "
                      f"{datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M:%S')} (UTC)")

    for scope in SCOPE_ORDER:
        doc.add_heading(SCOPE_TITLES[scope], level=1)
        doc.add_paragraph(f"Наименование проекта: {project.get('name', '')}")
        scope_sessions = [s for s in sessions if s.get("scope") == scope]
        if not scope_sessions:
            doc.add_paragraph("Итераций нет.")
            continue
        for s in scope_sessions:
            label = (s.get("label") or "").strip() or f"Итерация {s['id']}"
            doc.add_heading(f"Итерация №{s['id']} — {label}", level=2)
            mode = MODE_LABELS.get(s.get("mode", ""), s.get("mode", ""))
            doc.add_paragraph(
                f"Режим: {mode}. Дата начала: {_fmt_dt(s.get('started_at'))}, "
                f"дата завершения: {_fmt_dt(s.get('finished_at'))}.")
            items = by_session.get(s["id"], [])
            if items:
                _add_change_table(doc, items)
            else:
                doc.add_paragraph("Изменений в этой итерации нет.")
    return doc


def report_bytes(project: dict[str, Any], sessions: list[dict[str, Any]],
                 changes: list[dict[str, Any]]) -> bytes:
    """Готовый файл .docx в виде байтов."""
    import io

    buf = io.BytesIO()
    build_report(project, sessions, changes).save(buf)
    return buf.getvalue()
