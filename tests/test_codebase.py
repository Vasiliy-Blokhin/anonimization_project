"""Сквозной тест движка кодовой базы: скан -> применение -> контроль -> восстановление."""
from __future__ import annotations

import re

from app.engine.codebase import CodebaseEngine, ScanOptions
from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer

KW = KeywordSet.parse("order, personnel, bonus")


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_scan_finds_replacements(sample_repo):
    engine = CodebaseEngine(sample_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    assert scan.files_scanned >= 5
    assert scan.files_matched >= 4
    assert scan.total_replacements > 30
    paths = {p.path for p in scan.plans}
    assert any(p.endswith("main.py") for p in paths)
    assert any(p.endswith("api.js") for p in paths)


def test_cross_language_consistency(sample_repo):
    """Одинаковые фрагменты заменяются одинаково в Python и JS."""
    engine = CodebaseEngine(sample_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    py_plan = next(p for p in scan.plans if p.path.endswith("main.py"))
    js_plan = next(p for p in scan.plans if p.path.endswith("api.js"))
    py_new = {r.old: r.new for r in py_plan.replacements}
    js_new = {r.old: r.new for r in js_plan.replacements}
    assert py_new["bonus"] == js_new["bonus"]
    assert py_new["personnel"] == js_new["personnel"]


def test_apply_removes_keywords(sample_repo, manager):
    before = snapshot(sample_repo)
    engine = CodebaseEngine(sample_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    project = manager.create_project("ТестКод", str(sample_repo))
    storage = manager.storage_for(project["slug"])
    session_id = storage.create_session("code", "apply")
    result = engine.apply(scan, storage, session_id)
    storage.finish_session(session_id, "done", result)

    assert result["applied_files"] == scan.files_matched
    assert not result["errors"]
    after = snapshot(sample_repo)
    assert after != before
    for path, content in after.items():
        low = content.lower()
        for kw in ("order", "personnel", "bonus"):
            assert kw not in low, f"{kw} остался в {path}"
    # журнал заполнен: одна запись на уникальный фрагмент файла
    changes = storage.list_changes(scope="code")
    assert len(changes) == result["applied_changes"]
    assert sum(c["occurrences"] for c in changes) == result["applied_replacements"]
    # резервные копии соответствуют оригиналам
    backups = dict(storage.list_file_backups(session_id))
    for path, content in before.items():
        if path in backups:
            assert backups[path] == content
    storage.close()


def test_restore_returns_originals(sample_repo, manager):
    before = snapshot(sample_repo)
    engine = CodebaseEngine(sample_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    project = manager.create_project("Восстановление", str(sample_repo))
    storage = manager.storage_for(project["slug"])
    session_id = storage.create_session("code", "apply")
    engine.apply(scan, storage, session_id)

    result = engine.restore_all(storage)
    assert result["restored_files"] == scan.files_matched
    assert snapshot(sample_repo) == before
    # статусы изменений переведены в restored
    assert storage.count_changes(scope="code", status="applied") == 0
    assert storage.count_changes(scope="code", status="restored") > 0
    storage.close()


def test_apply_deduplicates_identical_fragments(tmp_path, manager):
    """Одинаковые значения в файле — одна запись журнала со счётчиком,
    при этом заменяются все вхождения."""
    (tmp_path / "mod.py").write_text(
        "def calc(customer_id):\n"
        "    # считаем по customer\n"
        "    total = customer_id + 1  # customer again\n"
        "    return customer_id\n",
        encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KeywordSet.parse("customer"), NeutralNamer())
    scan = engine.build_plan()
    project = manager.create_project("Дедуп", str(tmp_path))
    storage = manager.storage_for(project["slug"])
    session_id = storage.create_session("code", "apply")
    result = engine.apply(scan, storage, session_id)

    assert result["applied_replacements"] > result["applied_changes"]
    content = (tmp_path / "mod.py").read_text(encoding="utf-8")
    assert "customer" not in content.lower()
    changes = storage.list_changes(scope="code")
    ident = [c for c in changes if c["kind"] == "identifier"]
    assert len(ident) == 1 and ident[0]["occurrences"] == 3
    storage.close()


def test_selective_restore_covers_linked_occurrences(tmp_path, manager):
    """Выборочная отмена одной записи восстанавливает все связанные
    (одинаковые) значения фрагмента в файле."""
    (tmp_path / "mod.py").write_text(
        "def calc(customer_id):\n"
        "    total = customer_id + 1\n"
        "    return customer_id\n",
        encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KeywordSet.parse("customer"), NeutralNamer())
    scan = engine.build_plan()
    project = manager.create_project("Связанные", str(tmp_path))
    storage = manager.storage_for(project["slug"])
    session_id = storage.create_session("code", "apply")
    engine.apply(scan, storage, session_id)

    change = storage.list_changes(scope="code")[0]
    assert change["occurrences"] == 3
    engine.restore_change(change)
    content = (tmp_path / "mod.py").read_text(encoding="utf-8")
    assert content.count("customer_id") == 3
    storage.close()


def test_restore_all_preserves_contour_edits(tmp_path, manager):
    """Восстановление не перезаписывает файлы из бэкапов: правки,
    сделанные в обезличенном проекте, сохраняются."""
    (tmp_path / "mod.py").write_text(
        "def calc(customer_id):\n    return customer_id\n",
        encoding="utf-8")
    original = (tmp_path / "mod.py").read_text(encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KeywordSet.parse("customer"), NeutralNamer())
    scan = engine.build_plan()
    project = manager.create_project("Контур", str(tmp_path))
    storage = manager.storage_for(project["slug"])
    session_id = storage.create_session("code", "apply")
    engine.apply(scan, storage, session_id)

    # работа в открытом контуре: новый код в обезличенном проекте
    target = tmp_path / "mod.py"
    target.write_text(target.read_text(encoding="utf-8")
                      + "\ndef added():\n    return 42\n", encoding="utf-8")

    result = engine.restore_all(storage)
    assert not result["errors"]
    content = target.read_text(encoding="utf-8")
    assert "customer_id" in content            # оригинал возвращён
    assert "def added():" in content           # правки контура сохранены
    assert content != original                 # файл не откатился к бэкапу
    storage.close()


def test_gitignore_respected(tmp_path):
    (tmp_path / ".gitignore").write_text("secret_folder/\n", encoding="utf-8")
    (tmp_path / "secret_folder").mkdir()
    (tmp_path / "secret_folder" / "a.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("order = 2\n", encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    assert [p.path for p in scan.plans] == ["b.py"]


def test_apply_idempotent_offsets(sample_repo):
    engine = CodebaseEngine(sample_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    plan = scan.plans[0]
    with open(sample_repo / plan.path, encoding="utf-8", newline="") as fh:
        content = fh.read()
    out = CodebaseEngine.apply_plan_to_content(content, plan)
    assert len(out) != len(content)


# ---------- вложенные фрагменты, кириллица, кодировки ----------

CYR_SRC = (
    '"""Модуль учёта клиентских заказов.\n\nДемонстрация: заказы клиентов.\n"""\n'
    'заказ_клиента = 1\n\n\n'
    'class ЗаказБлок:\n'
    '    """Описание клиентского заказа."""\n\n'
    '    def получитьЗаказ(self, заказИд):\n'
    '        query = "SELECT заказ_имя FROM заказы WHERE заказ_ид = %s"\n'
    '        # комментарий про заказ и Заказчика\n'
    '        return query % заказИд\n'
)


def _applied(root, scan, path):
    """Текст файла после применения плана — офсеты построены по точному
    содержимому файла (переносы не нормализуются, читаем raw)."""
    plan = next(p for p in scan.plans if p.path == path)
    with open(root / path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    return CodebaseEngine.apply_plan_to_content(text, plan), plan


def test_nested_fragments_in_code_strings_comments(tmp_path):
    (tmp_path / "a.py").write_text(
        "customername = 'customers'\n"
        "# список customers и getcustomerdata\n", encoding="utf-8")
    scan = CodebaseEngine(tmp_path, KeywordSet.parse("customer"), NeutralNamer()).build_plan()
    out, plan = _applied(tmp_path, scan, "a.py")
    assert "customer" not in out.lower()
    repl = {r.old: r.new for r in plan.replacements}
    assert repl["customername"].endswith("name")       # заменён только вложенный фрагмент
    assert repl["getcustomerdata"].startswith("get")
    assert repl["customers"].endswith("s")
    # одно слово в строке и в комментарии маскируется одинаково
    assert out.count(repl["customers"]) == 2


def test_phrase_masked_inside_comment(tmp_path):
    (tmp_path / "a.py").write_text('x = 1  # см. customer invoice и acme-corp\n', encoding="utf-8")
    scan = CodebaseEngine(tmp_path, KeywordSet.parse("customer invoice, acme-corp"),
                          NeutralNamer()).build_plan()
    out, _ = _applied(tmp_path, scan, "a.py")
    assert "customer" not in out.lower() and "acme" not in out.lower()
    assert out.count("[MASK_") == 2


def test_cyrillic_code_strings_comments(tmp_path):
    (tmp_path / "app.py").write_text(CYR_SRC, encoding="utf-8")
    scan = CodebaseEngine(tmp_path, KeywordSet.parse("заказ, заказчик"), NeutralNamer()).build_plan()
    out, plan = _applied(tmp_path, scan, "app.py")
    repl = {r.old: r.new for r in plan.replacements}
    assert "каза" not in out.lower() and "азчик" not in out.lower()
    assert repl["заказ_клиента"].endswith("_клиента")
    assert repl["ЗаказБлок"].endswith("Блок")
    assert repl["получитьЗаказ"].startswith("получить")
    assert repl["заказы"].endswith("ы")              # вложенный фрагмент слова в SQL
    assert repl["Заказчика"].endswith("а")


def test_cyrillic_docstring_removed_exactly(tmp_path):
    """col_offset в ast — байты UTF-8: с кириллицей границы докстринга должны
    оставаться точными, иначе «удаление докстрингов» захватывает следующий код."""
    (tmp_path / "app.py").write_text(
        "def f():\n"
        '    """' + "оченьдлинноеслово" * 8 + ' секрет"""\n'
        '    x = "секрет после докстринга"\n'
        "    return x\n", encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KeywordSet.parse("секрет"), NeutralNamer(),
                            ScanOptions(remove_docstrings=True))
    scan = engine.build_plan()
    out, plan = _applied(tmp_path, scan, "app.py")
    assert [r.kind for r in plan.replacements] == ["docstring_remove", "string"]
    assert "оченьдлинноеслово" not in out
    # строка с тем же ключевым словом — обычная строка, а не «докстринг»
    assert '"d1 после докстринга"' in out and "return x" in out


def test_apply_keeps_encoding_and_line_endings(tmp_path, fake_storage):
    cp1251 = '// Заказная позиция\r\nvar заказ_клиент = "Заказ";\r\n'.encode("cp1251")
    utf16 = "CREATE TABLE заказные_позиции (имя text);\r\n".encode("utf-16")
    (tmp_path / "win.cs").write_bytes(cp1251)
    (tmp_path / "u16.sql").write_bytes(utf16)
    engine = CodebaseEngine(tmp_path, KeywordSet.parse("заказ"), NeutralNamer())
    scan = engine.build_plan()
    assert scan.total_replacements == 4
    assert not engine.apply(scan, fake_storage, 1)["errors"]

    data = (tmp_path / "win.cs").read_bytes()
    assert b"\r\n" in data and "еактор" not in data.decode("cp1251")
    data = (tmp_path / "u16.sql").read_bytes()
    assert data.startswith(b"\xff\xfe") and "еактор" not in data.decode("utf-16")

    # правка в открытом контуре сохраняется, восстановление возвращает исходные байты
    with open(tmp_path / "win.cs", "ab") as fh:
        fh.write("// добавлено\r\n".encode("cp1251"))
    assert not engine.restore_all(fake_storage)["errors"]
    assert (tmp_path / "win.cs").read_bytes() == cp1251 + "// добавлено\r\n".encode("cp1251")
    assert (tmp_path / "u16.sql").read_bytes() == utf16
