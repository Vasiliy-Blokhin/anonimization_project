"""Генерация нейтральных имён с сохранением технического смысла.

Два режима:

1. Сегментная маскировка (кодовая база) — заменяются только фрагменты
   идентификатора, совпавшие с ключевыми словами (целые сегменты и
   вложенные в более длинные слова): ``fetchCustomerInvoice``
   -> ``fetchD1D2``, ``customername`` -> ``d1name``. Одинаковые исходники
   дают одинаковые замены во всех файлах и языках (мемоизация по нижнему
   регистру), что обеспечивает консистентность кросс-языковых связей
   (python <-> js по эндпоинтам). Буквы любого алфавита (латиница,
   кириллица) обрабатываются одинаково.

2. Полное переименование (БД) — объект целиком получает нейтральное имя
   по контексту и типу: ``customer_name`` (колонка) -> ``fld_1_txt``,
   ``invoice_date`` -> ``fld_2_ts``, ``customers`` (таблица) -> ``tbl_1``.
"""
from __future__ import annotations

import re
from threading import Lock

CTX_PREFIX = {
    "schema": "sch",
    "table": "tbl",
    "view": "vw",
    "column": "fld",
    "sequence": "seq",
    "index": "idx",
    "constraint": "cst",
    "trigger": "trg",
    "function": "fnc",
    "type": "typ",
}

# (regex на нижний регистр имени, суффикс типа) — латиница и кириллица
_TYPE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^ids?$|_ids?$)|(^|_)ид($|_)|идентификатор"), "id"),
    (re.compile(r"date|time|_at$|_on$|_ts$|дата|врем|_дт$"), "ts"),
    (re.compile(r"name|title|label|caption|subject|descr|comment"
                r"|имя|назван|описан|наимен|коммент|примечан|текст"), "txt"),
    (re.compile(r"email|e_mail|phone|mobile|contact|почт|телефон|контакт|мобил"), "cnt"),
    (re.compile(r"amount|price|cost|sum|total|balance|value|salary"
                r"|сумм|цен|стоим|остат|баланс|величин"), "val"),
    (re.compile(r"count|_num$|_qty$|number|quantity|cnt$|колич|номер|счет|счёт|числ"), "cnt"),
    (re.compile(r"status|state|_type$|_kind$|mode|статус|состояни|тип|режим|(^|_)вид($|_)"), "st"),
    (re.compile(r"(^is_|^has_|^can_|^should_|^allow_|flag|enabled|active)"
                r"|(^есть_|^имеет_|^может_|^можно_|^разреш|флаг|признак|включ|активн|удалён|удален)"), "flg"),
    (re.compile(r"url|uri|path|link|route|endpoint|href|адрес|ссылк|путь|урл"), "adr"),
]

def _split_camel(word: str, base: int) -> list[tuple[str, int, int]]:
    """camelCase / PascalCase / ACRONYMWord: части слова с офсетами.

    Регистр определяется по Unicode, поэтому работает и для кириллицы
    (``заказБлоков`` -> заказ + Блоков).
    """
    result: list[tuple[str, int, int]] = []
    start = 0
    for i in range(1, len(word)):
        if not word[i].isupper():
            continue
        # граница: строчная -> прописная (fetch|Customer) или акроним -> слово (XML|Http)
        if not word[i - 1].isupper() or (i + 1 < len(word) and word[i + 1].islower()):
            result.append((word[start:i], base + start, base + i))
            start = i
    result.append((word[start:], base + start, base + len(word)))
    return result


def split_segments(ident: str) -> list[tuple[str, int, int]]:
    """Разбить идентификатор на сегменты с офсетами.

    ``customer_name`` -> [(customer,0,8),(name,9,13)]
    ``fetchCustomerInvoice`` -> [(fetch,0,5),(Customer,5,13),(Invoice,13,20)]
    """
    if "_" in ident:  # snake_case: части между подчёркиваниями
        result: list[tuple[str, int, int]] = []
        pos = 0
        for piece in ident.split("_"):
            if piece:
                result.append((piece, pos, pos + len(piece)))
            pos += len(piece) + 1
        return result
    result = []
    for part in re.finditer(r"[^\W_]+", ident):  # буквы любого алфавита и цифры
        result.extend(_split_camel(part.group(0), part.start()))
    return result


def _neutral_token(n: int, sample: str) -> str:
    """Нейтральный токен с сохранением регистрового паттерна образца."""
    if sample.isupper():
        return f"D{n}"
    if sample[:1].isupper():
        return f"D{n}"
    return f"d{n}"


def _mask_runs(ident: str, keywords) -> list[tuple[int, int]]:
    """Что в идентификаторе заменяется нейтральными токенами: [(начало, конец)].

    Смежные совпавшие фрагменты — вплотную или через разделители — сливаются
    в одну цепочку и получают один токен (``customer_invoice`` -> ``d1``).
    """
    hits: set[tuple[int, int]] = set(keywords.find_hits(ident))
    segments = split_segments(ident)
    lows = [text.lower() for text, _, _ in segments]
    # короткие слова и фразы с ними ищутся только по целым сегментам
    # (customerId, customer_id) — внутри слов они неразличимы; в упрощённом
    # режиме прямое соответствие сегмента слову — для всех длин
    words = set(keywords.words)
    for (_, start, end), low in zip(segments, lows):
        if low in words and (keywords.simple or len(low) < keywords.min_fragment):
            hits.add((start, end))
    for phrase in keywords.phrases:
        parts = phrase.split(" ")
        for i in range(len(segments) - len(parts) + 1):
            if lows[i:i + len(parts)] == parts:
                hits.add((segments[i][1], segments[i + len(parts) - 1][2]))

    chosen: list[tuple[int, int]] = []
    for start, end in sorted(hits, key=lambda h: (h[0] - h[1], h[0])):
        if not any(start < e and s < end for s, e in chosen):  # длинные вне пересечений
            chosen.append((start, end))
    runs: list[tuple[int, int]] = []
    for start, end in sorted(chosen):
        if runs and not any(ch.isalnum() for ch in ident[runs[-1][1]:start]):
            runs[-1] = (runs[-1][0], end)
        else:
            runs.append((start, end))
    return runs


class NeutralNamer:
    """Детерминированный генератор нейтральных имён (на проект)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._seg_memo: dict[str, tuple] = {}   # ident.lower() -> [(начало, конец, номер токена)]
        self._full_memo: dict[tuple[str, str], str] = {}
        self._mask_memo: dict[str, str] = {}
        self._counters: dict[str, int] = {}
        self._seg_counter = 0
        self._mask_counter = 0
        self._used: set[str] = set()

    # -- сегментная маскировка (код) -------------------------------------

    def segment_mask(self, ident: str, keywords) -> str | None:
        """Заменить ключевые фрагменты идентификатора на нейтральные.

        Ключевое слово находится и целым сегментом, и вложенным в более
        длинный сегмент — заменяется только совпавший фрагмент:
        ``fetchCustomerInvoice`` -> ``fetchD1D2``, ``customer_name`` ->
        ``d1_name``, ``getcustomerdata`` -> ``getd1data``.

        Возвращает None, если идентификатор не затронут ключевыми словами.
        Номера токенов мемоизированы по ``ident.lower()`` — одинаковые исходники
        во всех файлах и языках получают одинаковые замены; регистр токена
        берётся из самого идентификатора.
        """
        key = ident.lower()
        memo = len(key) == len(ident)  # смена длины при lower() ломает офсеты
        with self._lock:
            layout = self._seg_memo.get(key) if memo else None
        if layout is None:
            runs = _mask_runs(ident, keywords)
            with self._lock:
                layout = self._seg_memo.get(key) if memo else None
                if layout is None:
                    layout = []
                    for start, end in runs:
                        self._seg_counter += 1
                        layout.append((start, end, self._seg_counter))
                    layout = tuple(layout)
                    if memo:
                        self._seg_memo[key] = layout
        if not layout:
            return None
        out = ident
        for start, end, n in reversed(layout):
            out = out[:start] + _neutral_token(n, ident[start:end]) + out[end:]
        return out

    # -- полное переименование (БД) ---------------------------------------

    def _next_full(self, ctx: str, suffix: str | None) -> str:
        prefix = CTX_PREFIX.get(ctx, "obj")
        n = self._counters.get(prefix, 0)
        while True:
            n += 1
            name = f"{prefix}_{n}"
            if suffix:
                name = f"{name}_{suffix}"
            if name not in self._used:
                break
        self._counters[prefix] = n
        self._used.add(name)
        return name

    def full_name(self, original: str, ctx: str) -> str:
        """Нейтральное имя объекта БД целиком (мемо на original.lower()+ctx)."""
        key = (original.lower(), ctx)
        with self._lock:
            if key in self._full_memo:
                return self._full_memo[key]
            low = original.lower()
            suffix = None
            for rx, suf in _TYPE_RULES:
                if rx.search(low):
                    suffix = suf
                    break
            name = self._next_full(ctx, suffix)
            self._full_memo[key] = name
            return name

    # -- маскировка произвольного текста ----------------------------------

    def mask_text(self, text: str, keywords) -> str:
        """Заменить вхождения ключевых слов/фраз в произвольный текст.

        Слово находится и целиком, и вложенным в более длинное слово —
        заменяется только совпавший фрагмент («Заказчика» -> «[MASK_1]а»).
        Кэш ключ — нижний регистр: варианты по регистру («Б» и «б»)
        получают одинаковый результат; кэшированный no-op (результат
        равен ключу) означает отсутствие вхождений — такой вариант
        возвращается без изменений, а не чужой маской.
        """
        key = text.lower()
        memo = len(key) == len(text)
        with self._lock:
            cached = self._mask_memo.get(key) if memo else None
        if cached is not None:
            return text if cached == key else cached
        out = keywords.substitute(text, self._mask_token)
        if memo:
            with self._lock:
                self._mask_memo[key] = out
        return out

    def _mask_token(self, sample: str) -> str:
        key = sample.lower()
        tok_memo = getattr(self, "_tok_memo", None)
        if tok_memo is None:
            tok_memo = {}
            self._tok_memo = tok_memo
        if key in tok_memo:
            return tok_memo[key]
        self._mask_counter += 1
        token = f"[MASK_{self._mask_counter}]"
        tok_memo[key] = token
        return token
