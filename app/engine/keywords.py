"""Парсинг и нормализация списка ключевых слов, поиск вложенных фрагментов."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_SPLIT_RE = re.compile(r"[,;\n\r\t]+")
# разделители внутри одного термина (acme-corp, System.String) — синонимы пробела
_INNER_SEP_RE = re.compile(r"[-.\s]+")
# чем части фразы могут быть соединены в тексте: пробелы, _, -, .
_PHRASE_JOIN = r"[\s_\-.]*"
_PHRASE_JOIN_SEP = r"[\s_\-.]+"
# не встроено в буквы/цифры (подчёркивание и прочие разделители допустимы)
_WHOLE = r"(?<![^\W_])", r"(?![^\W_])"

MIN_FRAGMENT = 3


@dataclass
class KeywordSet:
    """Набор ключевых слов и фраз для поиска.

    Сравнение регистронезависимое (в том числе для кириллицы). Фразы из
    нескольких слов поддерживаются (например, "customer invoice" найдёт
    customer_invoice, customerInvoice). Разделители внутри термина
    взаимозаменяемы: acme-corp, acme_corp и AcmeCorp — одно и то же.

    Обычный режим: слова длиной от MIN_FRAGMENT ищутся и как вложенные
    фрагменты — внутри более длинных слов (customers, customername,
    заказчику). Короткие слова (id, db) — только целиком, чтобы не ломать
    чужие идентификаторы.

    simple=True — упрощённый поиск: только прямое соответствие, каждый
    термин совпадает целиком со словом/сегментом (customers не найдёт
    customer), без вложенных фрагментов и без склейки фраз без
    разделителей.
    """
    words: list[str] = field(default_factory=list)      # однословные, lower
    phrases: list[str] = field(default_factory=list)    # многословные, lower, слова через пробел
    simple: bool = False                                # упрощённый поиск: только прямое соответствие

    def __post_init__(self) -> None:
        alts: list[tuple[int, str]] = []
        for w in self.words:
            rx = re.escape(w)
            if self.simple or len(w) < MIN_FRAGMENT:
                rx = _WHOLE[0] + rx + _WHOLE[1]
            alts.append((len(w), rx))
        for ph in self.phrases:
            parts = ph.split(" ")
            if self.simple:
                # прямое соответствие: строгие границы и явные разделители
                rx = (_WHOLE[0]
                      + _PHRASE_JOIN_SEP.join(re.escape(p) for p in parts)
                      + _WHOLE[1])
            else:
                # склейка без разделителя допустима, когда все части различимы сами по себе
                join = _PHRASE_JOIN if all(len(p) >= MIN_FRAGMENT or p.isdigit() for p in parts) \
                    else _PHRASE_JOIN_SEP
                rx = join.join(re.escape(p) for p in parts)
            alts.append((len(ph), rx))
        # длинные термины первыми: в каждой позиции побеждает самый длинный
        # (customer area > customer, customer > custom)
        alts.sort(key=lambda a: a[0], reverse=True)
        self._rx = re.compile("|".join(rx for _, rx in alts) or r"(?!x)x", re.IGNORECASE)
        plain = [(_WHOLE[0] + re.escape(w) + _WHOLE[1]) if self.simple else re.escape(w)
                 for w in self.words]
        plain += [(_WHOLE[0]
                   + _PHRASE_JOIN_SEP.join(re.escape(p) for p in ph.split(" "))
                   + _WHOLE[1]) if self.simple
                  else _PHRASE_JOIN_SEP.join(re.escape(p) for p in ph.split(" "))
                  for ph in self.phrases]
        plain.sort(key=len, reverse=True)
        self._plain = re.compile("|".join(plain) or r"(?!x)x", re.IGNORECASE)
        # предфильтр may_match: один проход regex без копии lower() —
        # на больших файлах не тратится память под копию текста
        pre = [re.escape(w) for w in self.words]
        pre += [re.escape(p) for ph in self.phrases for p in ph.split(" ")]
        self._prefilter = re.compile("|".join(pre) or r"(?!x)x", re.IGNORECASE)

    @classmethod
    def parse(cls, text: str | list[str], simple: bool = False) -> "KeywordSet":
        if isinstance(text, str):
            raw = _SPLIT_RE.split(text)
        else:
            raw = []
            for item in text:
                raw.extend(_SPLIT_RE.split(str(item)))
        seen: set[str] = set()
        words: list[str] = []
        phrases: list[str] = []
        for item in raw:
            norm = " ".join(_INNER_SEP_RE.sub(" ", item).strip().lower().split())
            if not norm or norm in seen:
                continue
            seen.add(norm)
            if " " in norm:
                phrases.append(norm)
            else:
                words.append(norm)
        # длинные фразы первыми, чтобы «customer invoice» выигрывал у «customer"
        phrases.sort(key=len, reverse=True)
        words.sort(key=len, reverse=True)
        return cls(words=words, phrases=phrases, simple=simple)

    def __bool__(self) -> bool:
        return bool(self.words or self.phrases)

    def as_list(self) -> list[str]:
        return list(self.phrases) + list(self.words)

    @property
    def min_fragment(self) -> int:
        return MIN_FRAGMENT

    # ---------- поиск ----------

    def may_match(self, text_lower: str) -> bool:
        """Грубая проверка «может ли текст содержать хоть один термин».

        Один regex-проход по оригинальному тексту (регистр не важен) —
        на порядки дешевле полной разметки файла; если ни одно слово/часть
        фразы не встречается, файл можно пропустить целиком. Это
        надмножество: любое совпадение полного поиска содержит термин
        как подстроку (без учёта регистра).
        """
        return self._prefilter.search(text_lower) is not None

    def find_hits(self, text: str) -> list[tuple[int, int]]:
        """Вхождения терминов в тексте: [(начало, конец)] без пересечений.

        Термин находится и целиком, и вложенным в более длинное слово; в
        каждой позиции побеждает самый длинный из подходящих терминов.
        """
        return [(m.start(), m.end()) for m in self._rx.finditer(text)]

    def substitute(self, text: str, repl) -> str:
        """Заменить каждое найденное вхождение на результат repl(фрагмент)."""
        return self._rx.sub(lambda m: repl(m.group(0)), text)

    def match_substring(self, value: str) -> str | None:
        """Вернуть первую совпавшую фразу/слово как подстроку value (lower)."""
        m = self._plain.search(value)
        return m.group(0).lower() if m else None

    def match_segment(self, segment: str) -> bool:
        """Совпадение слова с одним сегментом идентификатора.

        Точное совпадение всегда; вложенный фрагмент — только для слов длиной
        >= 3, чтобы «id» не ломало любой идентификатор.
        """
        return bool(self.find_hits(segment))
