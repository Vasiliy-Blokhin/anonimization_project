"""Извлечение фрагментов кода: идентификаторы, строки, комментарии, эндпоинты.

Работает без AST (универсально для любых языков): лексический разбор
строк и комментариев по синтаксису языка, поверх «чистого» кода —
регулярная разметка идентификаторов. Даёт точные офсеты для замен.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

# kind: identifier | string | comment | endpoint
@dataclass
class Occurrence:
    kind: str
    start: int
    end: int
    text: str
    line: int


@dataclass
class LanguageSpec:
    line_comments: tuple[str, ...] = ()
    block_comments: tuple[tuple[str, str], ...] = ()
    quotes: tuple[str, ...] = ('"', "'")


SPECS: dict[str, LanguageSpec] = {
    "py": LanguageSpec(line_comments=("#",), block_comments=(("'''", "'''"), ('"""', '"""')), quotes=('"', "'")),
    "js": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "ts": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "jsx": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "tsx": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "vue": LanguageSpec(line_comments=("//", "<!--"), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "sql": LanguageSpec(line_comments=("--",), block_comments=(("/*", "*/"),), quotes=("'", '"')),
    "java": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "kt": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "go": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "`")),
    "cs": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'", "@\"")),
    "php": LanguageSpec(line_comments=("//", "#"), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "rb": LanguageSpec(line_comments=("#",), block_comments=(), quotes=('"', "'")),
    "c": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "cpp": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "rs": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "html": LanguageSpec(line_comments=("<!--",), block_comments=(("<!--", "-->"),), quotes=('"', "'")),
    "css": LanguageSpec(line_comments=(), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "scss": LanguageSpec(line_comments=("//",), block_comments=(("/*", "*/"),), quotes=('"', "'")),
    "sh": LanguageSpec(line_comments=("#",), block_comments=(), quotes=('"', "'")),
    "bash": LanguageSpec(line_comments=("#",), block_comments=(), quotes=('"', "'")),
    "yaml": LanguageSpec(line_comments=("#",), block_comments=(), quotes=('"', "'")),
    "yml": LanguageSpec(line_comments=("#",), block_comments=(), quotes=('"', "'")),
    "json": LanguageSpec(line_comments=(), block_comments=(), quotes=('"',)),
    "md": LanguageSpec(line_comments=(), block_comments=(), quotes=()),
    "txt": LanguageSpec(line_comments=(), block_comments=(), quotes=()),
    "sqlx": LanguageSpec(line_comments=("--",), block_comments=(("/*", "*/"),), quotes=("'", '"')),
}

# буквы любого алфавита (латиница, кириллица, …), цифры и подчёркивание
IDENT_RE = re.compile(r"[^\W\d]\w*")
# пути эндпоинтов внутри строк: /api/v1/getCustomerInvoice?x=1
ENDPOINT_RE = re.compile(r"/(?:[\w\-~.{}$]+/?)+")


def language_for(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext in ("py", "pyw", "pyi"):
        return "py"
    return ext if ext in SPECS else "txt"


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


line_of = _line_of  # публичное имя для остальных модулей движка


def _scan_string(code: str, start: int, quote: str) -> int:
    """Вернуть офсет закрывающей кавычки строки, начинающейся в start."""
    i = start + len(quote)
    n = len(code)
    while i < n:
        ch = code[i]
        if ch == "\\":
            i += 2
            continue
        if quote == "`" and code.startswith("${", i):
            # шаблонная подстановка: пропускаем сбалансированные скобки
            depth = 1
            i += 2
            while i < n and depth:
                ch2 = code[i]
                if ch2 == "{":
                    depth += 1
                elif ch2 == "}":
                    depth -= 1
                elif ch2 in "'\"":
                    # строка внутри подстановки: до парной кавычки, «\n»
                    # или конца файла — всегда с продвижением (рекурсия на
                    # непарной кавычке зацикливалась, не сдвигая позицию)
                    j = i + 1
                    while j < n and code[j] != "\n" and code[j] != ch2:
                        j += 2 if code[j] == "\\" else 1
                    i = j + 1 if j < n and code[j] == ch2 else j
                    continue
                i += 1
            continue
        if code.startswith(quote, i):
            return i + len(quote) - 1
        if ch == "\n" and quote != "`" and quote != "'\"\"\"" and quote != "'''":
            # незакрытая строка — обрываем
            return i - 1 if i > start else start
        i += 1
    return n - 1


def extract_occurrences(code: str, lang: str) -> list[Occurrence]:
    """Разметить код на фрагменты: строки, комментарии, идентификаторы.

    Линейная сложность по длине файла: переход к ближайшему кандидату на
    открытие строки/комментария — регулярным поиском по первым символам
    (без посимвольного среза остатка файла), номера строк — бинарным
    поиском по заранее собранным началам строк.
    """
    spec = SPECS.get(lang, SPECS["txt"])
    n = len(code)
    occ: list[Occurrence] = []
    starts = [0]
    starts.extend(m.end() for m in re.finditer("\n", code))

    def line_at(pos: int) -> int:
        return bisect_right(starts, pos)

    line_starts = sorted(spec.line_comments, key=len, reverse=True)
    block_openers = sorted(spec.block_comments, key=lambda p: len(p[0]), reverse=True)
    quote_openers = sorted(spec.quotes, key=len, reverse=True)

    # первый символ любого открывателя — прыжки между кандидатами
    first_chars = sorted({o[0] for o in spec.line_comments}
                         | {o[0] for o, _ in spec.block_comments}
                         | {q[0] for q in spec.quotes})
    jump = (re.compile("[" + "".join(re.escape(c) for c in first_chars) + "]")
            if first_chars else None)

    parts: list[str] = []   # «чистый» код: фрагменты кода + пробелы на месте строк/комментариев
    last = 0               # конец последнего найденного комментария/строки
    if jump is not None:
        i = 0
        while i < n:
            m = jump.search(code, i)
            if m is None:
                break
            i = m.start()
            matched = False
            for opener in line_starts:
                if code.startswith(opener, i):
                    end = code.find("\n", i)
                    end = n - 1 if end == -1 else end - 1
                    occ.append(Occurrence("comment", i, end + 1, code[i:end + 1], line_at(i)))
                    parts.append(code[last:i])
                    parts.append(" " * (end + 1 - i))
                    last = i = end + 1
                    matched = True
                    break
            if matched:
                continue
            for opener, closer in block_openers:
                if code.startswith(opener, i):
                    depth = 1
                    j = i + len(opener)
                    while j < n and depth:
                        if code.startswith(opener, j) and opener != closer:
                            depth += 1
                            j += len(opener)
                            continue
                        if code.startswith(closer, j):
                            depth -= 1
                            j += len(closer)
                            continue
                        j += 1
                    occ.append(Occurrence("comment", i, j, code[i:j], line_at(i)))
                    parts.append(code[last:i])
                    parts.append(" " * (j - i))
                    last = i = j
                    matched = True
                    break
            if matched:
                continue
            for opener in quote_openers:
                if code.startswith(opener, i):
                    j = _scan_string(code, i, opener) + 1
                    occ.append(Occurrence("string", i, j, code[i:j], line_at(i)))
                    parts.append(code[last:i])
                    parts.append(" " * (j - i))
                    last = i = j
                    matched = True
                    break
            if not matched:
                i += 1

    parts.append(code[last:])
    clean = "".join(parts)
    # --- идентификаторы по «чистому» коду ---
    for m in IDENT_RE.finditer(clean):
        occ.append(Occurrence("identifier", m.start(), m.end(), m.group(0), line_at(m.start())))

    occ.sort(key=lambda o: (o.start, 0 if o.kind != "identifier" else 1))
    return occ


def find_endpoints(text: str) -> list[tuple[int, int, str]]:
    """Найти пути эндпоинтов в строковом литерале."""
    return [(m.start(), m.end(), m.group(0)) for m in ENDPOINT_RE.finditer(text)]
