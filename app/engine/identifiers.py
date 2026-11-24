"""Извлечение фрагментов кода: идентификаторы, строки, комментарии, эндпоинты.

Работает без AST (универсально для любых языков): лексический разбор
строк и комментариев по синтаксису языка, поверх «чистого» кода —
регулярная разметка идентификаторов. Даёт точные офсеты для замен.
"""
from __future__ import annotations

import re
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
                if code[i] == "{":
                    depth += 1
                elif code[i] == "}":
                    depth -= 1
                elif code[i] in "'\"`" and code[i] != "`":
                    i = _scan_string(code, i, code[i])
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
    """Разметить код на фрагменты: строки, комментарии, идентификаторы."""
    spec = SPECS.get(lang, SPECS["txt"])
    n = len(code)
    masked = list(code)  # не-код заменяем пробелами (длина и \n сохраняются)
    occ: list[Occurrence] = []

    # --- комментарии и строки одним проходом ---
    i = 0
    line_starts = sorted(spec.line_comments, key=len, reverse=True)
    block_openers = sorted(spec.block_comments, key=lambda p: len(p[0]), reverse=True)
    quote_openers = sorted(spec.quotes, key=len, reverse=True)

    while i < n:
        rest = code[i:]
        matched = False
        for opener in line_starts:
            if rest.startswith(opener):
                end = code.find("\n", i)
                end = n - 1 if end == -1 else end - 1
                occ.append(Occurrence("comment", i, end + 1, code[i:end + 1], _line_of(code, i)))
                for k in range(i, end + 1):
                    if masked[k] != "\n":
                        masked[k] = " "
                i = end + 1
                matched = True
                break
        if matched:
            continue
        for opener, closer in block_openers:
            if rest.startswith(opener):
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
                occ.append(Occurrence("comment", i, j, code[i:j], _line_of(code, i)))
                for k in range(i, min(j, n)):
                    if masked[k] != "\n":
                        masked[k] = " "
                i = j
                matched = True
                break
        if matched:
            continue
        for opener in quote_openers:
            if rest.startswith(opener):
                end_close = _scan_string(code, i, opener)
                j = end_close + 1
                occ.append(Occurrence("string", i, j, code[i:j], _line_of(code, i)))
                for k in range(i, min(j, n)):
                    if masked[k] != "\n":
                        masked[k] = " "
                i = j
                matched = True
                break
        if not matched:
            i += 1

    clean = "".join(masked)
    # --- идентификаторы по «чистому» коду ---
    for m in IDENT_RE.finditer(clean):
        occ.append(Occurrence("identifier", m.start(), m.end(), m.group(0), _line_of(code, m.start())))

    occ.sort(key=lambda o: (o.start, 0 if o.kind != "identifier" else 1))
    return occ


def find_endpoints(text: str) -> list[tuple[int, int, str]]:
    """Найти пути эндпоинтов в строковом литерале."""
    return [(m.start(), m.end(), m.group(0)) for m in ENDPOINT_RE.finditer(text)]
