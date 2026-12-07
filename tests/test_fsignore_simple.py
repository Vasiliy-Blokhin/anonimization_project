"""Тесты игнорирования по .gitignore и упрощённого поиска."""
from __future__ import annotations

from pathlib import Path

from app.engine.codebase import CodebaseEngine, ScanOptions
from app.engine.fsignore import IgnoreMatcher
from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer

KW = KeywordSet.parse("order")


def _mk(root: Path, rel: str, text: str = "order = 1\n") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_nested_gitignore(tmp_path):
    """Правила вложенного .gitignore действуют внутри своего каталога."""
    _mk(tmp_path, "a.py")
    _mk(tmp_path, "sub/b.py")
    _mk(tmp_path, "sub/keep/c.py")
    (tmp_path / "sub" / ".gitignore").write_text("b.py\n", encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    assert sorted(p.as_posix() for p in engine.iter_files()) == ["a.py", "sub/keep/c.py"]


def test_negation_reincludes(tmp_path):
    """«!» отменяет исключение в том же .gitignore."""
    (tmp_path / ".gitignore").write_text("*.log\n!important.log\n", encoding="utf-8")
    for name in ("x.log", "important.log"):
        p = tmp_path / name
        p.write_text("order\n", encoding="utf-8")
    m = IgnoreMatcher(tmp_path)
    assert m.check_child("", "x.log", False)
    assert not m.check_child("", "important.log", False)


def test_dir_only_pattern_keeps_file(tmp_path):
    """«dir/» исключает каталог, но не файл с тем же именем."""
    (tmp_path / ".gitignore").write_text("gen/\n", encoding="utf-8")
    _mk(tmp_path, "gen/x.py")
    (tmp_path / "gen.txt").write_text("order = 1\n", encoding="utf-8")
    m = IgnoreMatcher(tmp_path)
    assert m.check_child("", "gen", True)
    assert not m.check_child("", "gen.txt", False)


def test_anchored_pattern(tmp_path):
    """Шаблон с «/» привязан к корню: каталог на глубине не исключается."""
    (tmp_path / ".gitignore").write_text("/outs\n", encoding="utf-8")
    _mk(tmp_path, "outs/skip.py")
    _mk(tmp_path, "deep/outs/keep.py")
    _mk(tmp_path, "root.py")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    got = sorted(p.as_posix() for p in engine.iter_files())
    assert got == ["deep/outs/keep.py", "root.py"]


def test_ignored_root_files(tmp_path):
    """Паттерны без «/» действуют на любом уровне."""
    (tmp_path / ".gitignore").write_text("*.tmp\nsecrets\n", encoding="utf-8")
    _mk(tmp_path, "a.py")
    _mk(tmp_path, "d/b.tmp")
    _mk(tmp_path, "d/secrets/c.py")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    assert [p.as_posix() for p in engine.iter_files()] == ["a.py"]


def test_parent_exclusion_cuts_branch(tmp_path):
    """Каталог, исключённый целиком, не возвращается отрицанием внутри."""
    (tmp_path / ".gitignore").write_text("vendorx/\n", encoding="utf-8")
    _mk(tmp_path, "vendorx/x.py")
    (tmp_path / "vendorx" / ".gitignore").write_text("!x.py\n", encoding="utf-8")
    _mk(tmp_path, "y.py")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    assert [p.as_posix() for p in engine.iter_files()] == ["y.py"]


# ---------- упрощённый поиск: только прямое соответствие ----------

def test_simple_search_whole_words_only(tmp_path):
    """Прямое соответствие: customers не совпадает с customer."""
    (tmp_path / "m.py").write_text(
        "customer = 1\n"
        "customers = 2\n"
        "customer_name = 3\n"
        "fetchCustomerInvoice = 4\n"
        "customerInvoice = 5\n",
        encoding="utf-8")
    kw_simple = KeywordSet.parse("customer", simple=True)
    engine = CodebaseEngine(tmp_path, kw_simple, NeutralNamer())
    olds = {r.old for p in engine.build_plan().plans for r in p.replacements}
    # старое значение — весь идентификатор; маскируется только прямое совпадение
    assert "customer" in olds
    assert "customers" not in olds
    assert "customer_name" in olds          # сегмент snake_case совпал напрямую
    assert "fetchCustomerInvoice" in olds    # сегмент Customer — прямое совпадение
    assert "customerInvoice" in olds         # сегмент customer — прямое совпадение

    # обычный режим находит и вложенные фрагменты
    kw_full = KeywordSet.parse("customer")
    engine = CodebaseEngine(tmp_path, kw_full, NeutralNamer())
    olds = {r.old for p in engine.build_plan().plans for r in p.replacements}
    assert "customer" in olds
    assert "customers" in olds
    assert "fetchCustomerInvoice" in olds
    assert "customerInvoice" in olds


def test_simple_search_in_strings_and_comments(tmp_path):
    (tmp_path / "s.py").write_text(
        'q = "customer invoice data"\n'
        'r = "customerinvoice"\n'      # без разделителя — не прямое соответствие
        "# customers list\n",
        encoding="utf-8")
    kw = KeywordSet.parse("customer invoice", simple=True)   # фраза — один термин
    engine = CodebaseEngine(tmp_path, kw, NeutralNamer())
    olds = {r.old for p in engine.build_plan().plans for r in p.replacements}
    assert "customer invoice" in olds  # фраза с явным разделителем — совпадает
    assert "customerinvoice" not in olds
    assert "customers" not in olds


def test_may_match_prefilter(tmp_path):
    """Файл без вхождений терминов пропускается, но план по-прежнему полный."""
    (tmp_path / "hit.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "miss.py").write_text("data = 2\n", encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    assert scan.files_scanned == 2
    assert [p.path for p in scan.plans] == ["hit.py"]


def test_exclude_dirs_name_and_path(tmp_path):
    """Исключённые каталоги: имя — на любом уровне, путь с «/» — от корня."""
    _mk(tmp_path, "keep.py")
    _mk(tmp_path, "vendor/x.py")
    _mk(tmp_path, "deep/vendor/z.py")
    _mk(tmp_path, "src/gen/y.py")
    _mk(tmp_path, "src/ok.py")
    _mk(tmp_path, "src_gen/ok2.py")       # похожий префикс — не исключается
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer(),
                           exclude_dirs=["vendor", "src/gen", "..", "", "  "])
    got = sorted(p.as_posix() for p in engine.iter_files())
    assert got == ["keep.py", "src/ok.py", "src_gen/ok2.py"]


def test_exclude_dirs_affect_scan_and_manual(tmp_path):
    """Исключения действуют и на скан кода, и на ручные правки (список файлов)."""
    from app.engine.manual import ManualEngine

    _mk(tmp_path, "a.py", "order = 1\n")
    _mk(tmp_path, "gen/b.py", "order = 2\n")
    scan = CodebaseEngine(tmp_path, KW, NeutralNamer(),
                          exclude_dirs=["gen"]).build_plan()
    assert [p.path for p in scan.plans] == ["a.py"]
    assert scan.files_scanned == 1          # gen/b.py даже не читается
    assert ManualEngine(tmp_path, exclude_dirs=["gen"]).project_files() == ["a.py"]
    # без исключений — всё на месте
    assert sorted(ManualEngine(tmp_path).project_files()) == ["a.py", "gen/b.py"]


def test_gitignore_toggle(tmp_path):
    """use_gitignore=False: .gitignore не действует, служебные каталоги
    и исключённые пользователем каталоги исключаются как раньше."""
    (tmp_path / ".gitignore").write_text("secret/\n", encoding="utf-8")
    _mk(tmp_path, "secret/s.py", "order = 1\n")
    _mk(tmp_path, "b.py", "order = 2\n")
    _mk(tmp_path, "keep/c.py", "order = 3\n")

    on = CodebaseEngine(tmp_path, KW, NeutralNamer())          # по умолчанию
    assert sorted(p.as_posix() for p in on.iter_files()) == ["b.py", "keep/c.py"]

    off = CodebaseEngine(tmp_path, KW, NeutralNamer(), use_gitignore=False)
    assert sorted(p.as_posix() for p in off.iter_files()) == \
        ["b.py", "keep/c.py", "secret/s.py"]

    # исключённые каталоги работают и при выключенном gitignore
    both = CodebaseEngine(tmp_path, KW, NeutralNamer(),
                          exclude_dirs=["keep"], use_gitignore=False)
    assert sorted(p.as_posix() for p in both.iter_files()) == \
        ["b.py", "secret/s.py"]


def test_progress_callback(tmp_path):
    """Колбэк хода получает счётчики всех файлов и финальное состояние."""
    _mk(tmp_path, "a.py")
    _mk(tmp_path, "b.py")
    calls: list[tuple[int, int, str]] = []
    scan = CodebaseEngine(tmp_path, KW, NeutralNamer()).build_plan(
        progress=lambda done, total, cur, m, r: calls.append((done, total, cur)))
    assert scan.files_scanned == 2
    assert [c[0] for c in calls] == [0, 1, 2]
    assert calls[-1][:2] == (2, 2)


def test_docstring_spans_with_expression_bodies(tmp_path):
    """Lambda/IfExp с Subscript в body не ломают разметку докстрингов."""
    (tmp_path / "lam.py").write_text(
        '"""Модуль заказов order."""\n'
        "items = [1, 2]\n"
        "get = lambda: items[0]\n"
        "pick = items[0] if items else items[1]\n"
        "order = get()\n",
        encoding="utf-8")
    scan = CodebaseEngine(tmp_path, KW, NeutralNamer()).build_plan()
    olds = {r.old for p in scan.plans for r in p.replacements}
    assert any("order" in o for o in olds)   # докстринг размечен, скан не упал
