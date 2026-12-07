"""Ручные правки файлов проекта: «найти → заменить» по файлу, каталогу или маске.

Правка ищет текст или регулярное выражение (с учётом или без учёта регистра,
целыми словами или подстрокой) и заменяет его заданным текстом. Сначала
строится план — предпросмотр: файлы, число замен, примеры строк и
предупреждения. Затем план применяется: файлы переписываются с сохранением
кодировки и переносов строк, а каждая изменённая строка попадает в журнал
(что, где, на что) и отменяется/повторяется наравне с автоматическими
заменами. Удалённая строка тоже обратима — она возвращается на своё место.
"""
from __future__ import annotations

import hashlib
import os
import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from ..config import MAX_FILE_SIZE_BYTES
from .codebase import KIND_MANUAL, KIND_MANUAL_DELETE, CodebaseEngine
from .keywords import KeywordSet
from .textio import TextDecodeError, encode, read, write
from .textio import serialize_source

SAMPLE_LIMIT = 30     # примеров строк на файл в предпросмотре
SAMPLE_RADIUS = 60    # сколько символов контекста показывать вокруг замены
GLOB_CHARS = "*?["


@dataclass
class ManualRule:
    """Одна правка: где искать, что найти и на что заменить."""
    target: str                 # путь, каталог или маска; несколько — через «;» или с новой строки
    find: str
    replace: str = ""
    regex: bool = False
    case_sensitive: bool = False
    whole_words: bool = False

    def pattern(self) -> re.Pattern[str]:
        """Скомпилированный поиск. ValueError — некорректная правка."""
        if not self.find:
            raise ValueError("Не задан текст для поиска")
        self._check_replace(self.replace)
        body = self.find if self.regex else re.escape(self.find)
        if self.whole_words:
            body = r"(?<!\w)(?:" + body + r")(?!\w)"
        try:
            return re.compile(body, 0 if self.case_sensitive else re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Некорректное регулярное выражение: {exc}") from exc

    def substitute(self, m: re.Match) -> str:
        """Текст, который встанет на место совпадения."""
        if not self.regex:
            return self.replace
        try:
            new = m.expand(self.replace)
        except (re.error, IndexError) as exc:
            raise ValueError(f"Некорректная замена «{self.replace}»: {exc}") from exc
        self._check_replace(new)
        return new

    @staticmethod
    def _check_replace(new: str) -> None:
        if "\n" in new:
            raise ValueError("Замена не должна содержать переводов строк")


@dataclass
class ManualFile:
    """Правки одного файла: результат и записи журнала."""
    path: str
    encoding: str
    digest: str                  # контрольная сумма исходника: план актуален, пока файл не изменён
    content: str                 # текст файла после правок
    edits: int = 0               # число совпадений
    records: list[tuple[str, str, str, int]] = field(default_factory=list)  # kind, было, стало, строка
    skipped: int = 0             # совпадения, перекрытые более ранней правкой
    warnings: list[str] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "encoding": self.encoding, "matches": self.edits,
                "skipped": self.skipped, "warnings": self.warnings, "samples": self.samples}


@dataclass
class ManualPlan:
    root: str
    files: list[ManualFile] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(f.edits for f in self.files)


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Маска в духе gitignore: * — внутри каталога, ** — на любую глубину."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE if os.name == "nt" else 0)


def _snippet(line: str, start: int, length: int) -> tuple[str, int]:
    """Фрагмент строки вокруг совпадения: (текст, офсет совпадения в нём)."""
    left = max(0, start - SAMPLE_RADIUS)
    right = min(len(line), start + length + SAMPLE_RADIUS)
    head = "…" if left else ""
    return (head + line[left:right] + ("…" if right < len(line) else ""),
            len(head) + start - left)


def _clip(text: str, limit: int = 80) -> str:
    text = text.strip() or "(пусто)"
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ManualEngine:
    def __init__(self, root: str | Path, exclude_dirs: list[str] | None = None,
                 use_gitignore: bool = True):
        self.root = Path(root).resolve()
        self._engine = CodebaseEngine(self.root, KeywordSet.parse("x"),
                                      exclude_dirs=exclude_dirs,
                                      use_gitignore=use_gitignore)

    # ---------- выбор файлов ----------

    def project_files(self) -> list[str]:
        """Файлы проекта, обрабатываемые сервисом (без игнорируемых и двоичных)."""
        return sorted(p.as_posix() for p in self._engine.iter_files())

    def _targets(self, target: str, errors: list[str]) -> list[str]:
        """Файлы правки по пути, каталогу или маске — только внутри корня проекта."""
        files: list[str] = []
        listed: list[str] | None = None   # список файлов проекта — по необходимости
        for item in re.split(r"[;\n]+", target):
            item = item.strip().replace("\\", "/")
            if not item:
                continue
            rel = PurePosixPath(item)
            if rel.is_absolute() or ".." in rel.parts:
                errors.append(f"{item}: путь должен быть внутри корня проекта")
                continue
            if any(ch in item for ch in GLOB_CHARS):
                if listed is None:
                    listed = self.project_files()
                found = [p for p in listed if _glob_regex(item).match(p)]
                files.extend(found)
                if not found:
                    errors.append(f"{item}: маска не нашла файлов")
                continue
            abs_path = self.root.joinpath(*rel.parts)
            try:
                inside = abs_path.resolve().is_relative_to(self.root)
            except OSError:
                inside = False
            if not inside:
                errors.append(f"{item}: путь должен быть внутри корня проекта")
                continue
            real = abs_path.resolve().relative_to(self.root).as_posix()
            if abs_path.is_dir():
                if listed is None:
                    listed = self.project_files()
                prefix = "" if real == "." else real + "/"
                found = [p for p in listed if p.startswith(prefix)]
                files.extend(found)
                if not found:
                    errors.append(f"{item}: в каталоге нет обрабатываемых файлов")
            elif abs_path.is_file():
                if abs_path.stat().st_size > MAX_FILE_SIZE_BYTES:
                    errors.append(f"{item}: файл больше лимита "
                                  f"({MAX_FILE_SIZE_BYTES // (1024 * 1024)} МБ)")
                else:
                    files.append(real)
            else:
                errors.append(f"{item}: файл не найден")
        return sorted(set(files))

    # ---------- план ----------

    def build_plan(self, rules: list[ManualRule]) -> ManualPlan:
        """План по текущему состоянию файлов. ValueError — некорректная правка."""
        compiled = [(rule, rule.pattern()) for rule in rules]
        plan = ManualPlan(root=str(self.root))
        by_path: dict[str, list[tuple[ManualRule, re.Pattern[str]]]] = {}
        for rule, rx in compiled:
            for path in self._targets(rule.target, plan.errors):
                by_path.setdefault(path, []).append((rule, rx))
        for path in sorted(by_path):
            try:
                mf = self._plan_file(path, by_path[path])
            except (OSError, TextDecodeError) as exc:   # TextDecodeError — наследник ValueError
                plan.errors.append(f"{path}: чтение: {exc}")
                continue
            except ValueError as exc:
                raise ValueError(f"{path}: {exc}") from exc
            if mf is not None:
                plan.files.append(mf)
        return plan

    def _plan_file(self, path: str, rules: list[tuple[ManualRule, re.Pattern[str]]]) -> ManualFile | None:
        text, source = read(self.root / path)
        edits, skipped = self._find_edits(text, rules)
        if not edits:
            return None

        new_content = text
        for start, end, new in sorted(edits, reverse=True):
            new_content = new_content[:start] + new + new_content[end:]

        records, samples, drop, warnings = _journal(text, new_content, edits, skipped)
        if drop:
            new_content = "\n".join(
                line for i, line in enumerate(new_content.split("\n")) if i not in drop)
        try:
            encode(new_content, source)
        except UnicodeEncodeError:
            raise ValueError(
                f"результат нельзя записать в кодировке файла {source.encoding} "
                "(в замене есть символы вне этой кодировки)") from None
        return ManualFile(path=path, encoding=source.encoding, digest=_digest(text),
                          content=new_content, edits=len(edits), records=records,
                          skipped=skipped, warnings=warnings, samples=samples)

    @staticmethod
    def _find_edits(text: str, rules: list[tuple[ManualRule, re.Pattern[str]]]
                    ) -> tuple[list[tuple[int, int, str]], int]:
        """Все совпадения всех правок: [(начало, конец, замена)] и число перекрытых."""
        edits: list[tuple[int, int, str]] = []
        starts: list[int] = []   # начала принятых диапазонов (сортировка)
        ends: list[int] = []
        skipped = 0
        for rule, rx in rules:
            for m in rx.finditer(text):
                start, end = m.start(), m.end()
                if start == end:
                    continue                      # пустое совпадение
                k = bisect_right(starts, start)
                if (k and ends[k - 1] > start) or (k < len(starts) and starts[k] < end):
                    skipped += 1                  # перекрыто более ранней правкой
                    continue
                starts.insert(k, start)
                ends.insert(k, end)
                edits.append((start, end, rule.substitute(m)))
        return edits, skipped

    # ---------- применение ----------

    def apply(self, plan: ManualPlan, storage, session_id: int) -> dict:
        """Применить план: файлы переписываются, в журнал пишется одна запись на
        уникальную пару (kind, было, стало) в файле — с числом строк. Удалённые
        строки записываются по одной: у каждой своё место в файле."""
        applied_files = applied_replacements = applied_changes = 0
        errors: list[str] = []
        for mf in plan.files:
            target = self.root / mf.path
            try:
                original, source = read(target)
            except (OSError, TextDecodeError) as exc:
                errors.append(f"{mf.path}: чтение: {exc}")
                continue
            if _digest(original) != mf.digest:
                errors.append(f"{mf.path}: файл изменён после предпросмотра — "
                              "проверьте правки заново")
                continue
            storage.save_file_backup(mf.path, original, session_id,
                                     encoding=serialize_source(source))
            try:
                write(target, mf.content, source)
            except (OSError, UnicodeEncodeError) as exc:
                errors.append(f"{mf.path}: запись: {exc}")
                continue
            applied_files += 1
            applied_replacements += len(mf.records)
            unique: dict[tuple[str, str, str], dict[str, Any]] = {}
            for kind, old, new, line in mf.records:
                if kind == KIND_MANUAL_DELETE:
                    storage.add_change(session_id=session_id, scope="code", path=mf.path,
                                       kind=kind, original=old, replaced="", line=line)
                    applied_changes += 1
                    continue
                slot = unique.setdefault((kind, old, new), {"line": line, "count": 0})
                slot["count"] += 1
            for (kind, old, new), slot in unique.items():
                storage.add_change(session_id=session_id, scope="code", path=mf.path,
                                   kind=kind, original=old, replaced=new,
                                   line=slot["line"], occurrences=slot["count"])
                applied_changes += 1
        return {
            "applied_files": applied_files,
            "applied_replacements": applied_replacements,
            "applied_changes": applied_changes,
            "errors": errors,
        }


def _journal(text: str, new_content: str, edits: list[tuple[int, int, str]], skipped: int
             ) -> tuple[list[tuple[str, str, str, int]], list[dict[str, Any]], set[int], list[str]]:
    """Записи журнала и примеры для предпросмотра.

    Замена не содержит переводов строк, поэтому для каждого совпадения известно,
    какие строки файла оно затронуло и какая строка получилась. Журнал хранит
    строки целиком («было» -> «стало») — отмена возвращает точный текст строки.
    """
    line_starts = [0] + [m.end() for m in re.finditer("\n", text)]
    old_lines = text.split("\n")
    new_lines = new_content.split("\n")
    records: dict[int, tuple[str, str, str, int]] = {}  # строка результата -> запись журнала
    deletes: list[tuple[str, str, str, int]] = []       # удалённые строки — по одной на строку
    blanked: set[int] = set()    # строки, ставшие пустыми: учтены и убираются из файла
    drop: set[int] = set()
    samples: list[dict[str, Any]] = []
    shift = 0                    # сколько строк убрали правки, обработанные раньше
    same_line = 0                # из них — на той же строке, где текущее совпадение
    cur_first = -1
    for start, end, new in sorted(edits):
        first = bisect_right(line_starts, start) - 1
        line_start = line_starts[first]
        span = text.count("\n", start, end)   # сколько переводов строк захвачено
        in_first = min(end, line_start + len(old_lines[first])) - start
        if first != cur_first:
            cur_first, same_line = first, 0
        new_index = first - (shift - same_line)
        removed = False
        if not new and start == line_start and (end == len(text) or text[end - 1] == "\n"):
            # совпадение — ровно целые строки вместе с их переводами: строк результата нет
            covered = old_lines[first:first + span + (0 if end > start and text[end - 1] == "\n" else 1)]
            shift += len(covered)
            same_line += len(covered)
            removed = True
            for offset, line in enumerate(covered):
                if line.strip():
                    deletes.append((new_index, first + offset, line))
        else:
            shift += span
            same_line += span
            block = old_lines[first:first + span + 1]
            result = new_lines[new_index]
            if not result.strip() and any(line.strip() for line in block):
                # правка оставила строку пустой — убираем её целиком, чтобы вернуть точно
                removed = True
                if new_index not in blanked:
                    blanked.add(new_index)
                    # «хвост» после последнего перевода строк — не строка файла, убирать нечего
                    if not (new_index == len(new_lines) - 1 and new_content.endswith("\n")):
                        drop.add(new_index)
                    for offset, line in enumerate(block):
                        if line.strip():
                            deletes.append((new_index, first + offset, line))
            else:
                candidate = (KIND_MANUAL, "\n".join(block), result, first + 1)
                kept = records.get(new_index)
                # несколько правок на одной строке дают одну запись; если правки слили
                # строки, остаётся запись с самым широким блоком «было»
                if candidate[1] != result and (
                        kept is None or candidate[1].count("\n") > kept[1].count("\n")):
                    records[new_index] = candidate

        if len(samples) < SAMPLE_LIMIT:
            before, b0 = _snippet(old_lines[first], start - line_start, in_first)
            if removed:
                after, a0, a1 = "", 0, 0
            elif span == 0:
                after, a0 = _snippet(result, start - line_start, len(new))
                a1 = a0 + len(new)
            else:
                after, a0 = _snippet(result, 0, 0)
                a1 = a0
            samples.append({"line": first + 1, "before": before, "b0": b0, "b1": b0 + in_first,
                            "after": after, "a0": a0, "a1": a1, "removed": removed})

    # Удалённая строка хранит не исходный номер, а место в файле ПОСЛЕ правки
    # (куда её вернуть): остальные удалённые строки выше уже убраны. Строки с
    # одним местом записываются в обратном исходном порядке — восстановление
    # идёт снизу вверх, и каждая встаёт точно на своё место.
    deletes.sort(key=lambda d: (d[0], -d[1]))
    ordered = (sorted(records.values(), key=lambda r: r[3])
               + [(KIND_MANUAL_DELETE, text, "", index + 1) for index, _, text in deletes])
    changed_from: Counter = Counter(old for kind, old, _, _ in ordered if kind == KIND_MANUAL)
    warnings: list[str] = []
    warned: set[str] = set()
    for kind, old, new, _ in ordered:
        # строки, уже равные результату, при отмене тоже вернутся к «было»
        foreign = old_lines.count(new) - changed_from[new]
        if kind == KIND_MANUAL and "\n" not in old and new not in warned and foreign > 0:
            warned.add(new)
            warnings.append(
                f"Строка-результат «{_clip(new)}» уже есть в файле ({foreign}) — "
                "при отмене правки такие строки тоже будут заменены")
    if skipped:
        warnings.append(f"Совпадений перекрыто более ранними правками: {skipped}")
    return ordered, samples, drop, warnings
