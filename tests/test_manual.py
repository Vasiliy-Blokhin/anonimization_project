"""Ручные правки: план, применение, журнал и восстановление (без PostgreSQL)."""
from __future__ import annotations

import pytest

from app.engine.codebase import CodebaseEngine
from app.engine.keywords import KeywordSet
from app.engine.manual import KIND_MANUAL, KIND_MANUAL_DELETE, ManualEngine, ManualRule

PY = (
    'клиент = "Клиент"\n'
    'x = 1  # Клиент\n'
    'CLIENT = 2\n'
    'foo клиенты bar\n'
    'строка с секретом\n'
    'last'
)


def project(tmp_path, files: dict[str, bytes | str]):
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


def plan_for(tmp_path, *rules: ManualRule):
    engine = ManualEngine(tmp_path)
    return engine, engine.build_plan(list(rules))


def test_literal_replace_records_changed_lines(tmp_path, fake_storage):
    project(tmp_path, {"a.py": PY})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", "клиент", "Заказчик"))
    assert not plan.errors and plan.total == 4          # две замены в первой строке
    mf = plan.files[0]
    assert mf.records == [
        (KIND_MANUAL, 'клиент = "Клиент"', 'Заказчик = "Заказчик"', 1),
        (KIND_MANUAL, 'x = 1  # Клиент', 'x = 1  # Заказчик', 2),
        (KIND_MANUAL, 'foo клиенты bar', 'foo Заказчикы bar', 4),
    ]
    assert mf.samples[0] == {
        "line": 1, "before": 'клиент = "Клиент"', "b0": 0, "b1": 6,
        "after": 'Заказчик = "Заказчик"', "a0": 0, "a1": 8, "removed": False}
    assert mf.warnings == []

    result = engine.apply(plan, fake_storage, 7)
    assert result == {"applied_files": 1, "applied_replacements": 3,
                      "applied_changes": 3, "errors": []}
    assert (tmp_path / "a.py").read_text("utf-8") == PY.replace("клиент", "Заказчик").replace("Клиент", "Заказчик")
    # бэкап хранит и сериализованный TextSource (кодировка/переносы оригинала)
    assert [(b[0], b[1]) for b in fake_storage.backups] == [("a.py", PY)]


def test_whole_words_and_case(tmp_path):
    project(tmp_path, {"a.py": PY})
    _, plan = plan_for(tmp_path, ManualRule("a.py", "CLIENT", "SERVER",
                                            case_sensitive=True, whole_words=True))
    assert plan.files[0].records == [(KIND_MANUAL, "CLIENT = 2", "SERVER = 2", 3)]
    _, plan = plan_for(tmp_path, ManualRule("a.py", "клиент", "X", whole_words=True))
    # регистр не учитывается: «Клиент» — тоже целое слово, «клиенты» — нет
    assert plan.files[0].records == [(KIND_MANUAL, 'клиент = "Клиент"', 'X = "X"', 1),
                                     (KIND_MANUAL, 'x = 1  # Клиент', 'x = 1  # X', 2)]


def test_regex_with_group(tmp_path):
    project(tmp_path, {"a.py": PY})
    _, plan = plan_for(tmp_path, ManualRule("a.py", r"# (\w+)", r"# N:\1", regex=True))
    assert plan.files[0].records == [(KIND_MANUAL, "x = 1  # Клиент", "x = 1  # N:Клиент", 2)]


def test_inline_deletion_keeps_line(tmp_path, fake_storage):
    project(tmp_path, {"a.py": PY})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", "с секретом", ""))
    assert plan.files[0].records == [(KIND_MANUAL, "строка с секретом", "строка ", 5)]
    engine.apply(plan, fake_storage, 1)
    assert (tmp_path / "a.py").read_text("utf-8") == PY.replace("строка с секретом", "строка ")
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.py").read_text("utf-8") == PY


@pytest.mark.parametrize("find, regex", [
    ("(?m)^строка с секретом\n", True),   # регулярка захватывает строку с переводом
    ("строка с секретом", False),         # текст: строка остаётся пустой и убирается
])
def test_whole_line_deletion_is_reversible(tmp_path, fake_storage, find, regex):
    project(tmp_path, {"a.py": PY + "\n"})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", find, "", regex=regex))
    assert plan.files[0].records == [(KIND_MANUAL_DELETE, "строка с секретом", "", 5)]
    engine.apply(plan, fake_storage, 1)
    assert "строка с секретом" not in (tmp_path / "a.py").read_text("utf-8")
    restored = CodebaseEngine(tmp_path, KeywordSet.parse("x"))
    # выборочно: отмена возвращает строку на место, повтор убирает её целиком
    restored.restore_change(fake_storage.changes[0])
    assert (tmp_path / "a.py").read_text("utf-8") == PY + "\n"
    restored.restore_change({**fake_storage.changes[0], "status": "restored"})
    assert "строка с секретом" not in (tmp_path / "a.py").read_text("utf-8")
    assert not restored.restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.py").read_text("utf-8") == PY + "\n"


def test_identical_lines_share_one_record(tmp_path, fake_storage):
    project(tmp_path, {"a.py": "todo: a\ntodo: b\ntodo: a\n"})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", "todo", "DONE"))
    assert plan.files[0].records == [(KIND_MANUAL, "todo: a", "DONE: a", 1),
                                     (KIND_MANUAL, "todo: b", "DONE: b", 2),
                                     (KIND_MANUAL, "todo: a", "DONE: a", 3)]
    engine.apply(plan, fake_storage, 1)
    kinds = sorted((c["original"], c["occurrences"]) for c in fake_storage.changes)
    assert kinds == [("todo: a", 2), ("todo: b", 1)]
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.py").read_text("utf-8") == "todo: a\ntodo: b\ntodo: a\n"


def test_targets_glob_directory_and_explicit_file(tmp_path):
    project(tmp_path, {
        "x.py": "foo\n", "s/b.py": "foo\n", "s/c.txt": "foo\n", "s/d/e.sql": "foo\n",
        "node_modules/x.py": "foo\n", ".gitignore": "ign/\n", "ign/y.py": "foo\n",
    })
    rule = ManualRule("**/*.py", "foo", "bar")
    engine, plan = plan_for(tmp_path, rule)
    assert [f.path for f in plan.files] == ["s/b.py", "x.py"]     # маска, игнор и служебные каталоги
    assert not plan.errors
    assert engine.project_files() == ["s/b.py", "s/c.txt", "s/d/e.sql", "x.py"]
    _, plan = plan_for(tmp_path, ManualRule("s", "foo", "bar"))
    assert [f.path for f in plan.files] == ["s/b.py", "s/c.txt", "s/d/e.sql"]
    _, plan = plan_for(tmp_path, ManualRule("*.py", "foo", "bar"))
    assert [f.path for f in plan.files] == ["x.py"]                # * не выходит за каталог
    # явно указанный файл допустим и вне обрабатываемых сервисом
    _, plan = plan_for(tmp_path, ManualRule("node_modules/x.py; ign/y.py", "foo", "bar"))
    assert sorted(f.path for f in plan.files) == ["ign/y.py", "node_modules/x.py"]


def test_targets_outside_project_root_rejected(tmp_path):
    project(tmp_path, {"x.py": "foo\n"})
    (tmp_path.parent / "outside.py").write_text("foo\n", encoding="utf-8")
    _, plan = plan_for(tmp_path, ManualRule("../outside.py", "foo", "bar"))
    assert plan.files == [] and len(plan.errors) == 1 and "внутри корня" in plan.errors[0]
    assert (tmp_path.parent / "outside.py").read_text("utf-8") == "foo\n"
    errors: list[str] = []
    files = ManualEngine(tmp_path)._targets("C:/Windows/win.ini; /etc/passwd; missing.py", errors)
    assert files == [] and len(errors) == 3


def test_overlapping_rules_first_wins(tmp_path):
    project(tmp_path, {"a.py": PY})
    _, plan = plan_for(tmp_path, ManualRule("a.py", "клиент", "X"), ManualRule("a.py", "Клиент", "Y"))
    assert plan.files[0].skipped == 4                     # все совпадения второй правки перекрыты
    assert {new for _, _, new, _ in plan.files[0].records} == {"X = \"X\"", "x = 1  # X", "foo Xы bar"}
    assert any("перекрыто" in w for w in plan.files[0].warnings)


def test_conflict_with_existing_line_is_warned(tmp_path):
    project(tmp_path, {"a.py": "Z = 1\nY = 1\n"})
    _, plan = plan_for(tmp_path, ManualRule("a.py", "Y = 1", "Z = 1"))
    assert plan.files[0].warnings and "уже есть в файле (1)" in plan.files[0].warnings[0]


def test_stale_plan_is_rejected(tmp_path, fake_storage):
    project(tmp_path, {"a.py": "foo\n"})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", "foo", "bar"))
    (tmp_path / "a.py").write_text("foo changed\n", encoding="utf-8")
    result = engine.apply(plan, fake_storage, 1)
    assert len(result["errors"]) == 1 and "изменён после предпросмотра" in result["errors"][0]
    assert result["applied_files"] == 0
    assert (tmp_path / "a.py").read_text("utf-8") == "foo changed\n"
    assert fake_storage.changes == []


@pytest.mark.parametrize("rule", [
    ManualRule("a.py", "", "x"),
    ManualRule("a.py", "(", "x", regex=True),
    ManualRule("a.py", "foo", "x\ny"),
])
def test_invalid_rules_rejected(tmp_path, rule):
    project(tmp_path, {"a.py": "foo\n"})
    with pytest.raises(ValueError):
        plan_for(tmp_path, rule)


def test_invalid_group_reference_in_replacement(tmp_path):
    project(tmp_path, {"a.py": "foo\n"})
    with pytest.raises(ValueError, match="Некорректная замена"):
        plan_for(tmp_path, ManualRule("a.py", "(foo)", r"\9", regex=True))


def test_encoding_and_line_endings_kept(tmp_path, fake_storage):
    src = "// Привет мир\r\nvar x = \"Привет\";\r\n".encode("cp1251")
    project(tmp_path, {"w.txt": src})
    engine, plan = plan_for(tmp_path, ManualRule("w.txt", "привет", "Пока"))
    assert plan.files[0].encoding == "cp1251"
    engine.apply(plan, fake_storage, 1)
    assert (tmp_path / "w.txt").read_bytes() == src.replace("Привет".encode("cp1251"), "Пока".encode("cp1251"))
    # правка в открытом контуре сохраняется, кодировка — тоже
    (tmp_path / "w.txt").write_bytes((tmp_path / "w.txt").read_bytes() + "// добавлено\r\n".encode("cp1251"))
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "w.txt").read_bytes() == src + "// добавлено\r\n".encode("cp1251")


def test_binary_and_missing_files_reported_not_touched(tmp_path):
    project(tmp_path, {"bin.dat": b"PK\x03\x04\x00\x00\xff"})
    _, plan = plan_for(tmp_path, ManualRule("bin.dat", "PK", "XX"))
    assert plan.files == [] and len(plan.errors) == 1 and "чтение" in plan.errors[0]
    assert (tmp_path / "bin.dat").read_bytes() == b"PK\x03\x04\x00\x00\xff"


def test_two_edits_on_one_line_give_one_record(tmp_path, fake_storage):
    project(tmp_path, {"a.py": "a = 1; b = 2\n"})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", "1", "9"), ManualRule("a.py", "2", "8"))
    assert plan.files[0].records == [(KIND_MANUAL, "a = 1; b = 2", "a = 9; b = 8", 1)]
    result = engine.apply(plan, fake_storage, 1)
    assert result["applied_replacements"] == 1 and result["applied_changes"] == 1
    assert (tmp_path / "a.py").read_text("utf-8") == "a = 9; b = 8\n"
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.py").read_text("utf-8") == "a = 1; b = 2\n"


def test_multiline_match_merges_lines_reversibly(tmp_path, fake_storage):
    src = "a = 1\nb = 2\nc = 3\n"
    project(tmp_path, {"a.py": src})
    # совпадение с переводами строк, но не «ровно целые строки»: строки сливаются в одну
    engine, plan = plan_for(tmp_path, ManualRule("a.py", r"1\nb = 2", "9", regex=True))
    assert plan.files[0].records == [(KIND_MANUAL, "a = 1\nb = 2", "a = 9", 1)]
    engine.apply(plan, fake_storage, 1)
    assert (tmp_path / "a.py").read_text("utf-8") == "a = 9\nc = 3\n"
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.py").read_text("utf-8") == src


@pytest.mark.parametrize("src, find", [
    ("a = 1\na = 1\nb\na = 1\n", r"(?m)^a = 1\n"),      # несколько строк одной регуляркой
    ("a\nb\nc\nd\n", r"(?m)^b\nc\n"),                     # соседние строки одним совпадением
    ("a\nb\nc\nd\n", r"(?m)^(a|c)\n"),                    # удалённые строки с пропусками
    ("  a\n    b\n\tc\n", r"(?m)^\s*[abc]\n"),           # строки с разным отступом
])
def test_several_deleted_lines_are_restored_in_place(tmp_path, fake_storage, src, find):
    """После удаления нумерация строк сдвигается: восстановление должно вернуть
    каждую строку точно на её место, а не по исходному номеру."""
    project(tmp_path, {"a.txt": src})
    engine, plan = plan_for(tmp_path, ManualRule("a.txt", find, "", regex=True))
    engine.apply(plan, fake_storage, 1)
    assert all(kind == KIND_MANUAL_DELETE for kind, _, _, _ in plan.files[0].records)
    left = [ln for ln in (tmp_path / "a.txt").read_text("utf-8").split("\n") if ln.strip()]
    assert len(left) == len([ln for ln in src.split("\n") if ln.strip()]) - len(plan.files[0].records)
    assert not CodebaseEngine(tmp_path, KeywordSet.parse("x")).restore_all(fake_storage)["errors"]
    assert (tmp_path / "a.txt").read_text("utf-8") == src


def test_selective_undo_keeps_indentation(tmp_path, fake_storage):
    """Строка возвращается точно — с отступом: для Python потеря отступа ломает код."""
    original = "def f():\n    if x:\n        return 1\n    return 2\n"
    project(tmp_path, {"a.py": original})
    engine, plan = plan_for(tmp_path, ManualRule("a.py", r"(?m)^        return 1\n", "", regex=True))
    engine.apply(plan, fake_storage, 1)
    without = "def f():\n    if x:\n    return 2\n"
    assert (tmp_path / "a.py").read_text("utf-8") == without
    restored = CodebaseEngine(tmp_path, KeywordSet.parse("x"))
    restored.restore_change(fake_storage.changes[0])
    assert (tmp_path / "a.py").read_text("utf-8") == original
    restored.restore_change({**fake_storage.changes[0], "status": "restored"})
    assert (tmp_path / "a.py").read_text("utf-8") == without
