"""Стабильность: страшные файлы, кривые входы, фаззинг — без вылетов.

Проверяются граничные случаи каждого слоя: лексер (незакрытые строки и
комментарии, бэксплейс в конце файла, вложенные шаблоны), кодировки
(BOM, UTF-16, cp1251, CRLF), кривые .gitignore и ключевые слова с
regex-метасимволами, а также фаззинг случайным содержимым. Главный
инвариант — roundtrip: применение плана и фрагментарное восстановление
возвращают файл к оригиналу.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from conftest import FakeStorage  # noqa: E402

from app.engine.codebase import CodebaseEngine  # noqa: E402
from app.engine.keywords import KeywordSet  # noqa: E402
from app.engine.namer import NeutralNamer  # noqa: E402

KW = KeywordSet.parse("order, customer, заказ")


def _scan(root: Path, keywords=None):
    return CodebaseEngine(root, keywords or KW, NeutralNamer()).build_plan()


# ---------------------------------------------------------------------------
# страшные файлы: лексер не падает и находит вхождения
# ---------------------------------------------------------------------------

ADVERSARIAL: dict[str, bytes | str] = {
    "empty.py": "",
    "only_comment.py": "# order\n",
    "no_final_newline.py": "order = 1",
    "unterminated_string.py": 'x = "abc order\ny = 2\n',
    "unterminated_triple.py": 'x = """abc order\nstill open\n',
    "unterminated_comment.js": "/* order never ends\nfunction f(){}\n",
    "backslash_at_eof.py": 'x = "order\\',
    "backslash_at_eof2.py": "x = 'order\\\\",
    "nested_template.js": "const x = `a ${ `b ${ order }` } ${ customer }`;",
    "template_with_quotes.js": "const x = `he said \"hi\" ${order}`;",
    "template_unbalanced.js": "const x = `a ${ order `;",
    "at_string.cs": 'var x = @"C:\\order""quoted""";',
    "sql_dashes.sql": "-- заказ\nSELECT order FROM t -- trailing\n",
    "many_quotes.py": "'" * 5000 + "order" + "'" * 5000,
    "long_line.py": "x = '" + "order data " * 20000 + "'",
    "weird_ident.py": "___ = 1\n__order__ = 2\n_1 = 3\nx_ = order\n",
    "emoji.py": "🎉order🎉 = 'customer'\n",
    "only_separators.py": "___-___-___\n",
    "numbers_only.py": "123 = 456\n",
    "docstring_then_junk.py": '"""Заказ клиента order."""\n"""second"""\n',
    "crlf.py": "order = 1\r\n# customer\r\n",
    "cr_only.py": "order = 1\r# customer\r",
    "mixed_eol.py": "order = 1\r\nx = 2\ny = 3\r\nz = 4\n",
    "null_byte.py": b"order = 1\x00\x01\x02binary",
    "utf16.py": "заказ = 'customer'\n".encode("utf-16"),
    "utf16_be.py": "заказ = 'customer'\n".encode("utf-16-be"),
    "utf8_bom.py": "﻿заказ = 'customer'\n",
    "cp1251.py": "заказ = 'customer'\n".encode("cp1251"),
    "latin1_junk.py": bytes(range(128, 256)) + b"\norder = 1\n",
    "regex_meta.py": "a+b(c) order * | \\ [ ] { } . ? $ ^\n",
    "indented_tabs.py": "\t\torder\t=\t1\n\t# customer\n",
    "deep_parens.py": "(" * 500 + "order" + ")" * 500 + "\n",
}


@pytest.fixture()
def adv_repo(tmp_path: Path) -> Path:
    for name, content in ADVERSARIAL.items():
        p = tmp_path / name
        if isinstance(content, str):
            p.write_text(content, encoding="utf-8", newline="")
        else:
            p.write_bytes(content)
    return tmp_path


def test_adversarial_files_scan_without_crash(adv_repo):
    """Лексер переваривает страшные файлы без исключений."""
    scan = _scan(adv_repo)
    assert scan.files_scanned == len(ADVERSARIAL)
    assert scan.files_matched > 0


def test_adversarial_roundtrip_restores_originals(adv_repo):
    """Применение + фрагментарное восстановление = исходные файлы (байт-в-байт)."""
    originals = {p.name: p.read_bytes()
                 for p in adv_repo.iterdir()}
    engine = CodebaseEngine(adv_repo, KW, NeutralNamer())
    scan = engine.build_plan()
    assert scan.total_replacements > 0, "страшные файлы должны давать замены"
    storage = FakeStorage()
    storage.changes_session = []
    engine.apply(scan, storage, session_id=1)
    assert not [c for c in storage.changes if c["original"] == ""]
    result = engine.restore_all(storage)
    assert not result["errors"]
    for name, data in originals.items():
        assert (adv_repo / name).read_bytes() == data, f"файл {name} не восстановлен"



def test_unterminated_string_still_finds_keywords(tmp_path):
    (tmp_path / "u.py").write_text('x = "abc order\ny = 2\n', encoding="utf-8")
    scan = _scan(tmp_path)
    assert scan.total_replacements >= 1


def test_backslash_eof_no_hang(tmp_path):
    """Бэксплейс последним символом не зацикливает лексер."""
    (tmp_path / "b.py").write_text('x = "order\\', encoding="utf-8")
    _scan(tmp_path)  # не падает и не виснет


def test_unterminated_string_roundtrip(tmp_path):
    """Ключевое слово в оборванной строке: маскируется и восстанавливается."""
    (tmp_path / "u.py").write_text('x = "abc order\ny = 2\n', encoding="utf-8")
    original = (tmp_path / "u.py").read_bytes()
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    assert scan.total_replacements >= 1
    storage = FakeStorage()
    engine.apply(scan, storage, session_id=1)
    result = engine.restore_all(storage)
    assert not result["missing"], result["missing"]
    assert not result["errors"]
    assert (tmp_path / "u.py").read_bytes() == original


def test_unterminated_string_at_eof_roundtrip(tmp_path):
    """Обрыв на последнем символе файла: контент не теряется при маскировании."""
    (tmp_path / "e.py").write_text('x = "orderY', encoding="utf-8")
    original = (tmp_path / "e.py").read_bytes()
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    assert scan.total_replacements >= 1
    storage = FakeStorage()
    engine.apply(scan, storage, session_id=1)
    result = engine.restore_all(storage)
    assert not result["missing"], result["missing"]
    assert (tmp_path / "e.py").read_bytes() == original


def test_embedded_identifier_not_token_masked(tmp_path):
    """Ключевое слово, встроенное в цифровой токен, маскируется как [MASK_n]:
    токен-маска d1 внутри «0d1» была бы невосстановима (защита целых токенов)."""
    (tmp_path / "m.py").write_text('s = "0order data"\n', encoding="utf-8")
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    news = {r.new for p in scan.plans for r in p.replacements}
    assert any("[MASK_" in n for n in news)
    original = (tmp_path / "m.py").read_bytes()
    storage = FakeStorage()
    engine.apply(scan, storage, session_id=1)
    result = engine.restore_all(storage)
    assert not result["missing"], result["missing"]
    assert (tmp_path / "m.py").read_bytes() == original


# ---------------------------------------------------------------------------
# кривые ключевые слова: метасимволы, пустые, гигантские
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "", "   ", ",,,", "!!!", "***", "a+b|c", "[", "]", "(", ")", "\\", "^$",
    "a" * 5000, "a b c d e " * 200, "заказ,ЗАКАЗ,Заказ", "1 2 3", "-", ".",
    "a-b-c", "_", "__", "!!a", "?*", "\n\n\n",
])
def test_keyword_parse_never_crashes(tmp_path, text):
    (tmp_path / "m.py").write_text("order = 1\n", encoding="utf-8")
    kw = KeywordSet.parse(text)
    if kw:  # пустой набор — просто нет замен
        _scan(tmp_path, kw)


def test_keyword_meta_in_search(tmp_path):
    """Слова-метасимволы ищутся как литералы, не как regex."""
    (tmp_path / "m.py").write_text("a+b(c) = 1\nx = 'a+b(c)'\n", encoding="utf-8")
    kw = KeywordSet.parse("a+b(c)")
    scan = _scan(tmp_path, kw)
    assert scan.total_replacements >= 1


def test_may_match_empty_and_meta():
    kw = KeywordSet.parse("a+b")
    assert kw.may_match("") is False
    assert kw.may_match("xx a+b yy") is True
    assert kw.may_match("clean text") is False


# ---------------------------------------------------------------------------
# кривые .gitignore
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content", [
    "!", "!!", "/**", "//", "\\", "**/x", "a/**/b", "***", "[", "!", "\n\n\n",
    "#", " # comment", "*.py\n!keep.py\n!*.py", "order/\n!order/x.py",
    "кириллица/\n", "a b c\n", "/./\n", "/../\n", "..\n", ".\n",
])
def test_gitignore_adversarial_no_crash(tmp_path, content):
    (tmp_path / ".gitignore").write_text(content, encoding="utf-8", newline="")
    (tmp_path / "a.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("order = 1\n", encoding="utf-8")
    _scan(tmp_path)  # любой кривой .gitignore не рушит обход


def test_gitignore_star_not_crossing_slash(tmp_path):
    """«*» не пересекает «/»: sub/*.py не трогает sub/deep/x.py;
    sub/keep.py возвращается отрицанием; но по git «sub/*» исключает и
    сам каталог sub/deep со всем содержимым."""
    (tmp_path / ".gitignore").write_text("sub/*.py\n!sub/keep.py\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "skip.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "sub" / "keep.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "sub" / "deep").mkdir()
    (tmp_path / "sub" / "deep" / "ok.py").write_text("order = 1\n", encoding="utf-8")
    got = {p.path for p in _scan(tmp_path).plans}
    assert "sub/skip.py" not in got      # sub/*.py
    assert "sub/keep.py" in got          # возвращён отрицанием
    assert "sub/deep/ok.py" in got       # глубже одной звезды — не задет


def test_gitignore_star_excludes_dir_entirely(tmp_path):
    """«sub/*» по семантике git исключает и каталог sub/deep — ветка целиком."""
    (tmp_path / ".gitignore").write_text("sub/*\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep").mkdir()
    (tmp_path / "sub" / "deep" / "ok.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "root.py").write_text("order = 1\n", encoding="utf-8")
    scan = _scan(tmp_path)
    assert [p.path for p in scan.plans] == ["root.py"]


# ---------------------------------------------------------------------------
# ast: невалидный и хитрый Python
# ---------------------------------------------------------------------------

def test_invalid_python_no_crash(tmp_path):
    (tmp_path / "broken.py").write_text(
        "def f(:\n  return 'order'\n", encoding="utf-8")
    scan = _scan(tmp_path)
    assert scan.total_replacements >= 1  # строки всё равно размечаются


@pytest.mark.parametrize("src", [
    '"""док"""\nx = lambda: y[0]\n',
    'x = a if b else c[0]\norder = 1\n',
    'match x:\n    case {"order": v}:\n        pass\n',
    'if (n := order) > 1:\n    pass\n',
    '@dec\nclass A:\n    class B:\n        """Заказ nested."""\n',
    'x = f"{order!r:>10}"\n',
    's = b"\\xff"\nt = rb"order"\n',
    'x = {"заказ": 1, "customer": 2}\n',
    'def f(*, kw=1, /, pos): return "order"\n',
    'x = y @ z\nm = a @= b\norder = 1\n',
])
def test_tricky_python_roundtrip(tmp_path, src):
    (tmp_path / "t.py").write_text(src, encoding="utf-8")
    original = (tmp_path / "t.py").read_bytes()
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    storage = FakeStorage()
    engine.apply(scan, storage, session_id=1)
    result = engine.restore_all(storage)
    assert not result["errors"]
    assert (tmp_path / "t.py").read_bytes() == original



# ---------------------------------------------------------------------------
# фаззинг: случайное содержимое — без исключений и зависаний
# ---------------------------------------------------------------------------

FUZZ_ALPHABET = list("'\"`#/*\\{}$%s()[]<>=+-_. \t\n\rабвАБВabcXYZ012") + [
    '"""', "'''", "${", "}", "//", "/*", "*/", "order", "customer", "заказ",
    "\\n", "\x00", "🎉", "‮",  # нуль, эмодзи, RTL-переопределение
]


def _fuzz_file(rng: random.Random) -> str:
    return "".join(rng.choice(FUZZ_ALPHABET) for _ in range(rng.randrange(0, 400)))


def test_fuzz_scan_never_crashes(tmp_path):
    """Случайное содержимое и случайные термины — только планы без исключений."""
    rng = random.Random(20261207)
    for i in range(150):
        name = f"f{i:03d}.py" if i % 2 else f"f{i:03d}.js"
        (tmp_path / name).write_text(_fuzz_file(rng), encoding="utf-8", newline="")
        (tmp_path / f"g{i:03d}.sql").write_text(_fuzz_file(rng), encoding="utf-8", newline="")
    terms = [_fuzz_file(rng).replace("\n", " ")[:12] for _ in range(5)]
    kw = KeywordSet.parse([t for t in terms if t.strip()] or "order")
    _scan(tmp_path, kw)


def test_fuzz_roundtrip_invariant(tmp_path):
    """Apply + restore возвращают байты оригинала на случайных файлах."""
    rng = random.Random(777)
    originals: dict[str, bytes] = {}
    for i in range(40):
        name = f"r{i:03d}.py"
        content = _fuzz_file(rng)
        # фазз-файлы с \x00 не читаются как текст — их движок пропустит
        content = content.replace("\x00", "0")
        (tmp_path / name).write_text(content, encoding="utf-8", newline="")
        originals[name] = (tmp_path / name).read_bytes()
    engine = CodebaseEngine(tmp_path, KW, NeutralNamer())
    scan = engine.build_plan()
    if scan.total_replacements:
        storage = FakeStorage()
        engine.apply(scan, storage, session_id=1)
        engine.restore_all(storage)
    for name, data in originals.items():
        assert (tmp_path / name).read_bytes() == data, f"{name}: roundtrip сломан"


def test_deeply_nested_dirs(tmp_path):
    """Глубокая вложенность каталогов — без переполнения рекурсии."""
    deep = tmp_path
    for i in range(60):
        deep = deep / f"d{i}"
    deep.mkdir(parents=True)
    (deep / "x.py").write_text("order = 1\n", encoding="utf-8")
    scan = _scan(tmp_path)
    assert any(p.path.endswith("x.py") for p in scan.plans)


def test_read_errors_skipped(tmp_path, monkeypatch):
    """Ошибки чтения отдельных файлов не рушат скан остальных."""
    (tmp_path / "ok.py").write_text("order = 1\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("order = 2\n", encoding="utf-8")
    from app.engine import textio

    real_read = textio.read
    def flaky(path):
        if path.name == "bad.py":
            raise OSError("диск недоступен")
        return real_read(path)
    monkeypatch.setattr(textio, "read", flaky)
    scan = _scan(tmp_path)
    assert scan.files_scanned == 2
    assert [p.path for p in scan.plans] == ["ok.py"]


def test_empty_project(tmp_path):
    """Пустой каталог — пустой план без ошибок."""
    scan = _scan(tmp_path)
    assert scan.files_scanned == 0
    assert scan.plans == []
