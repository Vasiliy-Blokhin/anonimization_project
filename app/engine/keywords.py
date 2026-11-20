"""Парсинг и нормализация списка ключевых слов."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_SPLIT_RE = re.compile(r"[,;\n\r\t]+")


@dataclass
class KeywordSet:
    """Набор ключевых слов и фраз для поиска.

    Сравнение регистронезависимое. Фразы из нескольких слов поддерживаются
    (например, "customer invoice" найдёт customer_invoice, customerInvoice).
    """

    words: list[str] = field(default_factory=list)      # однословные, lower
    phrases: list[str] = field(default_factory=list)    # многословные, lower, слова через пробел

    @classmethod
    def parse(cls, text: str | list[str]) -> "KeywordSet":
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
            norm = " ".join(item.strip().lower().split())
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
        return cls(words=words, phrases=phrases)

    def __bool__(self) -> bool:
        return bool(self.words or self.phrases)

    def as_list(self) -> list[str]:
        return list(self.phrases) + list(self.words)

    def match_substring(self, value: str) -> str | None:
        """Вернуть первую совпавшую фразу/слово как подстроку value (lower)."""
        low = value.lower()
        for ph in self.phrases:
            if ph in low:
                return ph
        for w in self.words:
            if w in low:
                return w
        return None

    def match_segment(self, segment: str) -> bool:
        """Совпадение слова с одним сегментом идентификатора.

        Точное совпадение всегда; подстрока — только для слов длиной >= 3,
        чтобы «id» не ломало любой идентификатор.
        """
        low = segment.lower()
        for w in self.words:
            if low == w or (len(w) >= 3 and w in low):
                return True
        for ph in self.phrases:
            if " " + ph + " " in " " + low + " ":
                return True
        return False
