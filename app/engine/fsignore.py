"""Игнорирование файлов по .gitignore — как в git, без внешних зависимостей.

Поддерживаются вложенные .gitignore (правила каталога действуют внутри него
и его подкаталогов), отрицания «!», паттерны каталогов с «/» на конце,
привязка к каталогу файла .gitignore (шаблоны с «/» внутри), маски * / **
и комментарии «#». Файлы и каталоги, исключённые родительским правилом,
не возвращаются отрицанием — родитель вырезает ветку целиком.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1024)
def _glob_regex(pattern: str) -> re.Pattern:
    """Маска gitignore → regex: «*» не пересекает «/», «**» пересекает.

    fnmatch неприменим: его «*» жадно съедает и «/» (sub/* исключал бы
    sub/deep/x.py), а у git «*» действует внутри одного каталога.
    """
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        if pattern.startswith("**/", i):
            out.append("(?:[^/]+/)*")
            i += 3
        elif pattern.startswith("/**", i):
            out.append("/.*")
            i += 3
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


@dataclass
class _Rule:
    """Одно правило .gitignore."""
    negation: bool
    dir_only: bool
    anchored: bool        # шаблон привязан к каталогу этого .gitignore
    pattern: str          # fnmatch-маска
    base: str             # каталог .gitignore относительно корня, "" — корень

    def _match(self, rel_from_base: str, name: str, is_dir: bool) -> bool:
        if self.dir_only and not is_dir:
            return False
        if self.anchored:
            # «/» в шаблоне — путь от каталога этого .gitignore;
            # «*» не пересекает разделитель каталогов
            return _glob_regex(self.pattern).match(rel_from_base) is not None
        # без «/» — совпадение с именем на любом уровне
        return fnmatch.fnmatch(name, self.pattern)


class IgnoreMatcher:
    """Правила игнорирования проекта: .gitignore всех уровней каталогов."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._cache: dict[str, list[_Rule]] = {}

    # ---------- разбор .gitignore ----------

    def _rules(self, rel_dir: str) -> list[_Rule]:
        """Правила .gitignore каталога rel_dir ("" — корень). Кэшируются."""
        if rel_dir in self._cache:
            return self._cache[rel_dir]
        rules: list[_Rule] = []
        gi = self.root / rel_dir / ".gitignore" if rel_dir else self.root / ".gitignore"
        text = ""
        try:
            if gi.is_file():
                text = gi.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        for raw in text.splitlines():
            line = raw.rstrip("\r")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            negation = line.startswith("!")
            if negation:
                line = line[1:]
            dir_only = line.endswith("/")
            line = line.rstrip("/")
            anchored = line.startswith("/") or "/" in line
            line = line.lstrip("/")
            if not line or line == "!":
                continue
            rules.append(_Rule(negation, dir_only, anchored, line, rel_dir))
        self._cache[rel_dir] = rules
        return rules

    # ---------- проверка ----------

    def check_child(self, parent_rel_dir: str, name: str, is_dir: bool) -> bool:
        """Игнорируется ли ребёнок (файл или каталог) каталога parent_rel_dir.

        Правила .gitignore каталога относятся к его содержимому, поэтому
        применяются правила корня и всех каталогов выше parent_rel_dir
        (включая его самого), от внешних к внутренним: побеждает последнее
        совпавшее правило (семантика git).
        """
        rel = f"{parent_rel_dir}/{name}" if parent_rel_dir else name
        chain: list[list[_Rule]] = []
        parts = parent_rel_dir.split("/") if parent_rel_dir else []
        for depth in range(len(parts) + 1):
            chain.append(self._rules("/".join(parts[:depth])))
        ignored = False
        for rules in chain:
            for rule in rules:
                prefix = rule.base + "/" if rule.base else ""
                if not rel.startswith(prefix):
                    continue
                rel_from_base = rel[len(prefix):]
                if rule._match(rel_from_base, name, is_dir):
                    ignored = not rule.negation
        return ignored
