"""Генерация нейтральных имён с сохранением технического смысла.

Два режима:

1. Сегментная маскировка (кодовая база) — заменяются только сегменты
   идентификатора, совпавшие с ключевыми словами: ``fetchCustomerInvoice``
   -> ``fetchD1D2``. Одинаковые исходники дают одинаковые замены во всех
   файлах и языках (мемоизация по нижнему регистру), что обеспечивает
   консистентность кросс-языковых связей (python <-> js по эндпоинтам).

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

# (regex на нижний регистр имени, суффикс типа)
_TYPE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(^ids?$|_ids?$)"), "id"),
    (re.compile(r"date|time|_at$|_on$|_ts$"), "ts"),
    (re.compile(r"name|title|label|caption|subject|descr|comment"), "txt"),
    (re.compile(r"email|e_mail|phone|mobile|contact"), "cnt"),
    (re.compile(r"amount|price|cost|sum|total|balance|value|salary"), "val"),
    (re.compile(r"count|_num$|_qty$|number|quantity|cnt$"), "cnt"),
    (re.compile(r"status|state|_type$|_kind$|mode"), "st"),
    (re.compile(r"(^is_|^has_|^can_|^should_|^allow_|flag|enabled|active)"), "flg"),
    (re.compile(r"url|uri|path|link|route|endpoint|href"), "adr"),
]

_SEGMENT_PART_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z0-9]*|[A-Z]+|[a-z0-9]+")


def split_segments(ident: str) -> list[tuple[str, int, int]]:
    """Разбить идентификатор на сегменты с офсетами.

    ``customer_name`` -> [(customer,0,8),(name,9,13)]
    ``fetchCustomerInvoice`` -> [(fetch,0,5),(Customer,5,13),(Invoice,13,20)]
    """
    result: list[tuple[str, int, int]] = []
    for part in re.finditer(r"[A-Za-z0-9]+", ident):
        base = part.start()
        # части между подчёркиваниями/цифрами — отдельные слоты
        if "_" in part.group(0):
            continue
        for seg in _SEGMENT_PART_RE.finditer(part.group(0)):
            result.append((seg.group(0), base + seg.start(), base + seg.end()))
    # для snake_case: точные части
    if "_" in ident:
        result = []
        pos = 0
        for piece in ident.split("_"):
            if piece:
                result.append((piece, pos, pos + len(piece)))
            pos += len(piece) + 1
    return result


def _neutral_token(n: int, sample: str) -> str:
    """Нейтральный токен с сохранением регистрового паттерна образца."""
    if sample.isupper():
        return f"D{n}"
    if sample[:1].isupper():
        return f"D{n}"
    return f"d{n}"


class NeutralNamer:
    """Детерминированный генератор нейтральных имён (на проект)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._seg_memo: dict[str, str] = {}
        self._full_memo: dict[tuple[str, str], str] = {}
        self._mask_memo: dict[str, str] = {}
        self._counters: dict[str, int] = {}
        self._seg_counter = 0
        self._mask_counter = 0
        self._used: set[str] = set()

    # -- сегментная маскировка (код) -------------------------------------

    def segment_mask(self, ident: str, keywords) -> str | None:
        """Заменить ключевые сегменты идентификатора на нейтральные.

        Возвращает None, если идентификатор не затронут ключевыми словами.
        Результат мемоизирован по ``ident.lower()`` — одинаковые исходники
        во всех файлах и языках получают одинаковые замены.
        """
        key = ident.lower()
        with self._lock:
            if key in self._seg_memo:
                return self._seg_memo[key]

        segments = split_segments(ident)
        if not segments:
            return None

        # фразы через несколько сегментов (только для snake_case склейки)
        lows = [s[0].lower() for s in segments]
        joined_us = "_".join(lows)
        camel_joined = "".join(lows)
        phrase_hits: list[tuple[int, int]] = []  # (seg_start_idx, seg_end_idx)
        for ph in getattr(keywords, "phrases", []):
            needle = ph.replace(" ", "_")
            i = joined_us.find(needle)
            if i >= 0:
                # маппинг символьного офсета на индексы сегментов
                run: list[int] = []
                acc = 0
                for idx, seg in enumerate(segments):
                    seg_len = len(lows[idx])
                    seg_start, seg_end = acc, acc + seg_len
                    if seg_end > i and seg_start < i + len(needle):
                        run.append(idx)
                    acc = seg_end + 1
                if run:
                    phrase_hits.append((run[0], run[-1] + 1))
                continue
            i = camel_joined.find(ph.replace(" ", ""))
            if i >= 0:
                run = []
                acc = 0
                for idx, seg in enumerate(segments):
                    seg_len = len(lows[idx])
                    if acc + seg_len > i and acc < i + len(ph.replace(" ", "")):
                        run.append(idx)
                    acc += seg_len
                if run:
                    phrase_hits.append((run[0], run[-1] + 1))

        matched: list[int] = []
        in_phrase: set[int] = set()
        for a, b in phrase_hits:
            in_phrase.update(range(a, b))
        for idx, (text, _, _) in enumerate(segments):
            if idx in in_phrase:
                matched.append(idx)
            elif keywords.match_segment(text):
                matched.append(idx)

        if not matched:
            return None

        # слив соседних совпавших сегментов в один токен
        runs: list[tuple[int, int]] = []
        start = prev = matched[0]
        for idx in matched[1:]:
            if idx == prev + 1:
                prev = idx
            else:
                runs.append((start, prev + 1))
                start = prev = idx
        runs.append((start, prev + 1))

        with self._lock:
            if key in self._seg_memo:
                return self._seg_memo[key]
            out = ident
            for a, b in reversed(runs):
                s_start = segments[a][1]
                s_end = segments[b - 1][2]
                self._seg_counter += 1
                token = _neutral_token(self._seg_counter, ident[s_start:s_end])
                out = out[:s_start] + token + out[s_end:]
            self._seg_memo[key] = out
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
        """Заменить вхождения ключевых слов/фраз в произвольный текст."""
        key = text.lower()
        with self._lock:
            if key in self._mask_memo:
                return self._mask_memo[key]
        out = text
        for ph in getattr(keywords, "phrases", []):
            pattern = re.compile(re.escape(ph), re.IGNORECASE)
            out = pattern.sub(lambda m: self._mask_token(m.group(0)), out)
        for w in getattr(keywords, "words", []):
            pattern = re.compile(
                r"(?<![A-Za-z0-9])" + re.escape(w) + r"(?![A-Za-z0-9])",
                re.IGNORECASE,
            )
            out = pattern.sub(lambda m: self._mask_token(m.group(0)), out)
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
