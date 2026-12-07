"""Движок обезличивания кодовой базы.

Режимы: сканирование (план замен без записи), применение (запись файлов
и фиксация в журнале), восстановление (полное фрагментарное — повторный
поиск обезличенных имён в текущих файлах с возвратом оригиналов, и
выборочное — одной записи журнала в обе стороны). Восстановление меняет
только сами фрагменты: правки, сделанные в обезличенном проекте,
сохраняются. Заменяются все связанные (одинаковые) значения фрагмента;
токен-фрагменты заменяются только целиком — вхождение, встроенное в
более длинный чужой токен, не трогается.

Опции сканирования (ScanOptions): учитывать/удалять комментарии и
докстринги. Докстринги определяются через ast для Python и по JSDoc
(/** ... */) для JS-подобных языков.

Консистентность между файлами и языками достигается детерминированным
порядком обхода (сортировка путей) и мемоизацией нейтральных имён:
одинаковые исходные фрагменты получают одинаковые замены в Python, JS,
SQL-строках и эндпоинтах.

Текст обрабатывается в Unicode: буквы любого алфавита (латиница, кириллица)
размечаются одинаково, ключевые слова находятся и вложенными фрагментами
более длинных слов — в идентификаторах, строках и комментариях. Кодировка
файла и переносы строк определяются при чтении и сохраняются при записи
(см. ``textio``).
"""
from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import MAX_FILE_SIZE_BYTES, SKIP_DIRS
from . import textio
from .fsignore import IgnoreMatcher
from .identifiers import Occurrence, extract_occurrences, find_endpoints, language_for
from .keywords import KeywordSet
from .namer import NeutralNamer
from .textio import TextDecodeError, TextSource

TEXT_EXTENSIONS = {
    "py", "pyw", "pyi", "js", "jsx", "ts", "tsx", "mjs", "cjs", "vue",
    "sql", "sqlx", "java", "kt", "go", "cs", "php", "rb", "c", "h",
    "cpp", "hpp", "rs", "html", "htm", "css", "scss", "less", "sh",
    "bash", "yaml", "yml", "json", "json5", "xml", "md", "txt", "ini",
    "cfg", "conf", "toml", "env", "properties", "gradle", "tf", "graphql",
    "gql", "proto", "lua", "r", "swift", "m", "mm", "scala", "pl", "pm",
}

# идентификаторы внутри строк и комментариев — буквы любого алфавита
IDENT_IN_STRING_RE = re.compile(r"[^\W\d]\w*")

# виды записей журнала ручных правок (engine.manual)
KIND_MANUAL = "manual"                # заменённая строка: было -> стало
KIND_MANUAL_DELETE = "manual_delete"  # удалённая строка: было -> ""


def _char_col(code: str, line_start: int, col: int) -> int:
    """Колонка узла ast в индекс символа строки.

    col_offset — офсет в байтах UTF-8 от начала строки; для кириллицы он
    больше числа символов, и без пересчёта границы докстринга заходили бы
    на следующий за ним код.
    """
    line_end = code.find("\n", line_start)
    line = code[line_start:len(code) if line_end == -1 else line_end]
    return len(line.encode("utf-8")[:col].decode("utf-8", errors="ignore"))


@dataclass
class ScanOptions:
    """Опции сканирования: учёт и удаление комментариев/докстрингов."""
    scan_comments: bool = True
    scan_docstrings: bool = True
    remove_comments: bool = False
    remove_docstrings: bool = False


@dataclass
class Replacement:
    kind: str            # identifier | string | comment | endpoint
    old: str
    new: str
    start: int
    end: int
    line: int


@dataclass
class FilePlan:
    path: str            # относительно корня проекта, posix-стиль
    language: str
    replacements: list[Replacement] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.replacements)


@dataclass
class ScanResult:
    root: str
    files_scanned: int = 0
    files_matched: int = 0
    plans: list[FilePlan] = field(default_factory=list)

    @property
    def total_replacements(self) -> int:
        return sum(len(p.replacements) for p in self.plans)


class CodebaseEngine:
    def __init__(self, root: str | Path, keywords: KeywordSet,
                 namer: NeutralNamer | None = None,
                 options: ScanOptions | None = None,
                 exclude_dirs: list[str] | None = None,
                 use_gitignore: bool = True):
        self.root = Path(root).resolve()
        self.keywords = keywords
        self.namer = namer or NeutralNamer()
        self.options = options or ScanOptions()
        # кэш разметки одинаковых строковых литералов (SQL, эндпоинты)
        self._string_cache: dict[str, tuple] = {}
        # учитывать ли .gitignore проекта при обходе (False — только
        # SKIP_DIRS и исключённые каталоги)
        self.use_gitignore = use_gitignore
        # исключённые из поиска каталоги проекта: запись без «/» — имя
        # каталога на любом уровне; с «/» — путь от корня проекта
        # (src/gen исключает src/gen и всё внутри, но не src/gen_data)
        self._exclude_names: set[str] = set()
        self._exclude_paths: set[str] = set()
        for item in exclude_dirs or []:
            norm = item.strip().replace("\\", "/").strip("/").lower()
            if not norm or ".." in norm.split("/"):
                continue
            (self._exclude_paths if "/" in norm else self._exclude_names).add(norm)

    def _is_excluded_dir(self, rel_dir: str, name: str) -> bool:
        """Каталог исключён пользователем: имя на любом уровне или путь от корня."""
        if name.lower() in self._exclude_names:
            return True
        child = f"{rel_dir}/{name}".lower() if rel_dir else name.lower()
        return child in self._exclude_paths

    # ---------- обход файлов ----------

    def iter_files(self) -> list[Path]:
        """Обрабатываемые файлы: без служебных каталогов (SKIP_DIRS), без
        исключённых пользователем каталогов и — если use_gitignore — без
        игнорируемых по .gitignore (вложенные .gitignore, отрицания «!»,
        паттерны каталогов «dir/»).

        Обход — os.scandir: атрибуты файла (размер) получаются тем же
        системным вызовом, что и имя, без отдельного stat на каждый файл.
        """
        files: list[Path] = []
        ignore = IgnoreMatcher(self.root) if self.use_gitignore else None

        def walk(abs_dir: str, rel_dir: str) -> None:
            with os.scandir(abs_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if (entry.name in SKIP_DIRS
                                or self._is_excluded_dir(rel_dir, entry.name)
                                or (ignore is not None
                                    and ignore.check_child(rel_dir, entry.name, True))):
                            continue
                        walk(entry.path,
                             f"{rel_dir}/{entry.name}" if rel_dir else entry.name)
                        continue
                    if ignore is not None and ignore.check_child(rel_dir, entry.name, False):
                        continue
                    ext = (entry.name.rsplit(".", 1)[-1].lower()
                           if "." in entry.name else "")
                    if ext not in TEXT_EXTENSIONS:
                        continue
                    if entry.stat(follow_symlinks=False).st_size > MAX_FILE_SIZE_BYTES:
                        continue
                except OSError:
                    continue
                files.append(Path(rel_dir, entry.name) if rel_dir
                             else Path(entry.name))

        walk(str(self.root), "")
        return files

    # ---------- планирование замен ----------

    @staticmethod
    def _py_docstring_spans(code: str) -> list[tuple[int, int]]:
        """Абсолютные офсеты строковых литералов-докстрингов Python (ast)."""
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError):
            return []
        # начала строк — только по «\n» (как при подсчёте номеров строк)
        starts = [0] + [m.end() for m in re.finditer("\n", code)]
        spans: list[tuple[int, int]] = []
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            # body бывает не только списком: у Lambda/IfExp это выражение
            # (например, Subscript) — такие узлы не содержат докстрингов
            if not isinstance(body, list) or not body:
                continue
            first = body[0]
            if not (isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                continue
            end_lineno = getattr(first, "end_lineno", None)
            end_col = getattr(first, "end_col_offset", None)
            if end_lineno is None or end_col is None:
                continue
            if first.lineno - 1 >= len(starts) or end_lineno - 1 >= len(starts):
                continue
            line_start, end_line_start = starts[first.lineno - 1], starts[end_lineno - 1]
            spans.append((line_start + _char_col(code, line_start, first.col_offset),
                          end_line_start + _char_col(code, end_line_start, end_col)))
        return spans

    def _plan_prose(self, o: Occurrence, kind: str, out: list[Replacement]) -> None:
        """Замены в комментарии/докстринге: либо удаление целиком, либо
        маскировка внутри, либо пропуск — по опциям сканирования."""
        is_doc = kind == "docstring"
        scan_ok = self.options.scan_docstrings if is_doc else self.options.scan_comments
        remove_ok = self.options.remove_docstrings if is_doc else self.options.remove_comments
        if remove_ok and self.keywords.match_substring(o.text):
            out.append(Replacement(
                "docstring_remove" if is_doc else "comment_remove",
                o.text, "", o.start, o.end, o.line))
        elif scan_ok:
            self._plan_string(o.text, o.start, o.line, out)

    def _plan_string(self, text: str, base: int, line: int, out: list[Replacement]) -> None:
        """Замены внутри строкового литерала и комментария (SQL, эндпоинты, текст).

        Одинаковые литералы (SQL-запросы, эндпоинты) повторяются в проектах
        сотни раз — результат кэшируется по тексту, смещения одинаковые.
        """
        cached = self._string_cache.get(text)
        if cached is None:
            cached = tuple(self._plan_string_fresh(text))
            self._string_cache[text] = cached
        for s, e, old, new in cached:
            out.append(Replacement("string", old, new, base + s, base + e, line))

    def _plan_string_fresh(self, text: str) -> list[tuple[int, int, str, str]]:
        """Замены внутри текста: [(начало, конец, было, стало)] без привязки к файлу."""
        spans: list[tuple[int, int, str, str]] = []  # s,e,old,new (офсеты в text)
        # занятость символов: bytearray со срезами C-уровня — линейно даже
        # на строках с десятками тысяч идентификаторов (SQL-дампы, минифицированный код)
        covered = bytearray(len(text))

        def take(start: int, end: int, old: str, new: str) -> None:
            spans.append((start, end, old, new))
            covered[start:end] = b"\x01" * (end - start)

        def is_covered(start: int, end: int) -> bool:
            return covered.find(1, start, end) != -1

        def mask_identifier(start: int, end: int) -> None:
            """Идентификатор внутри строки маскируется как в коде (d1_name).

            Вхождение, встроенное в более длинный токен (цифра рядом:
            «0заказ»), нельзя заменять нейтральным токеном — восстановление
            отличает маски по границам целых токенов и не нашло бы «d1»
            внутри «0d1». Такие фрагменты маскируются как текст [MASK_n] —
            он не лексический токен и восстанавливается в любом окружении.
            """
            seg = text[start:end]
            before = text[start - 1] if start > 0 else ""
            after = text[end] if end < len(text) else ""
            token = self._is_token_char
            whole = ((not before or not token(before))
                     and (not after or not token(after)))
            masked = (self.namer.segment_mask(seg, self.keywords) if whole
                      else self.namer.mask_text(seg, self.keywords))
            if masked and masked != seg:
                take(start, end, seg, masked)

        # 1) эндпоинты: маскировка по сегментам пути
        for s, e, path in find_endpoints(text):
            for m in IDENT_IN_STRING_RE.finditer(path):
                mask_identifier(s + m.start(), s + m.end())

        # 2) идентификаторы внутри строки (SQL: SELECT customer_name FROM ...)
        for m in IDENT_IN_STRING_RE.finditer(text):
            if not is_covered(m.start(), m.end()):
                mask_identifier(m.start(), m.end())

        # 3) остаток — ключевые слова и фразы, в том числе вложенные в более
        #    длинные слова («Заказчика» -> «[MASK_1]а»)
        for s, e in self.keywords.find_hits(text):
            if is_covered(s, e):
                continue
            frag = text[s:e]
            masked = self.namer.mask_text(frag, self.keywords)
            if masked != frag:
                take(s, e, frag, masked)

        return sorted(spans)

    def _read(self, rel: str) -> tuple[str, TextSource]:
        """Текст файла (переводы строк → «\n») и его кодировка/переносы для записи."""
        return textio.read(self.root / rel)

    def _plan_file(self, rel: Path, payload=None) -> FilePlan:
        lang = language_for(rel.name)
        if payload is None:
            try:
                payload = self._read(rel.as_posix())
            except (OSError, TextDecodeError):
                return FilePlan(rel.as_posix(), lang)
        code = payload[0]
        # быстрый предфильтр: ни одно слово/часть фразы не встречается в
        # файле — тяжёлая разметка не нужна (на больших проектах пропуск
        # большинства файлов даёт кратный выигрыш во времени)
        if not self.keywords.may_match(code):
            return FilePlan(rel.as_posix(), lang)
        occ = extract_occurrences(code, lang)
        plan = FilePlan(rel.as_posix(), lang)
        out: list[Replacement] = []
        # докстринги: Python — литералы из ast; JS-подобные — JSDoc /** */
        doc_spans: list[tuple[int, int]] = []
        if lang == "py" and ('"""' in code or "'''" in code):
            doc_spans = self._py_docstring_spans(code)

        def in_doc_spans(start: int, end: int) -> bool:
            return any(s <= start and end <= e for s, e in doc_spans)

        for o in occ:
            if o.kind == "identifier":
                # вхождение, встроенное в более длинный токен (цифра рядом:
                # «0заказ» — число 0 и имя), не заменяем: получилась бы
                # маска «d1» внутри «0d1», которую восстановление не
                # отличит от чужого кода (защита целых токенов)
                if not self._whole_run_at(code, o.start, o.end - o.start):
                    continue
                masked = self.namer.segment_mask(o.text, self.keywords)
                if masked and masked != o.text:
                    out.append(Replacement("identifier", o.text, masked, o.start, o.end, o.line))
            elif o.kind == "string":
                if in_doc_spans(o.start, o.end):
                    self._plan_prose(o, "docstring", out)
                else:
                    # границы литерала: у оборванной строки нет закрывающей
                    # кавычки — [1:-1] выбрасывал последний символ контента,
                    # и маска вставала вплотную к чужому символу (d14 + Y),
                    # что ломало восстановление (защита целых токенов)
                    head = o.text[:3]
                    if head in ('"""', "'''"):
                        q_len, closer = 3, head
                    elif o.text[:2] == '@"':
                        q_len, closer = 2, '"'
                    else:
                        q_len, closer = 1, o.text[:1]
                    inner = o.text[q_len:]
                    if len(inner) >= len(closer) and inner.endswith(closer):
                        inner = inner[:len(inner) - len(closer)]
                    self._plan_string(inner, o.start + q_len, o.line, out)
            elif o.kind == "comment":
                if in_doc_spans(o.start, o.end):
                    # Python: докстринг приходит как блочный «комментарий» """ """
                    self._plan_prose(o, "docstring", out)
                elif o.text.lstrip().startswith("/**"):
                    self._plan_prose(o, "docstring", out)
                else:
                    self._plan_prose(o, "comment", out)
        # убрать пересечения (на всякий случай) и сортировать
        out.sort(key=lambda r: r.start)
        clean: list[Replacement] = []
        last_end = -1
        for r in out:
            if r.start >= last_end:
                clean.append(r)
                last_end = r.end
        plan.replacements = clean
        return plan

    def build_plan(self, progress=None, workers: int = 8) -> ScanResult:
        """План замен по всем файлам проекта.

        Файлы читаются пулом потоков (дисковый ввод-вывод и декодирование
        освобождают GIL — на слабом ПК задержка открытия файлов скрывается
        конвейером), разметка идёт в главном потоке. Порядок обработки
        детерминированный — замены консистентны между файлами.

        progress(done, total, path, files_matched, replacements) — обратный
        вызов хода сканирования (для прогресс-бара); path — текущий файл.
        """
        result = ScanResult(root=str(self.root))
        files = self.iter_files()
        total = len(files)
        replacements = 0

        def read_one(rel: Path):
            try:
                return self._read(rel.as_posix())
            except (OSError, TextDecodeError):
                return None

        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for index, (rel, payload) in enumerate(zip(files, pool.map(read_one, files))):
                if progress is not None:
                    progress(index, total, rel.as_posix(),
                             result.files_matched, replacements)
                result.files_scanned += 1
                plan = self._plan_file(rel, payload)
                if plan.changed:
                    result.files_matched += 1
                    replacements += len(plan.replacements)
                    result.plans.append(plan)
        if progress is not None:
            progress(total, total, "", result.files_matched, replacements)
        return result

    # ---------- применение и восстановление ----------

    @staticmethod
    def apply_plan_to_content(code: str, plan: FilePlan) -> str:
        out = code
        for r in sorted(plan.replacements, key=lambda x: x.start, reverse=True):
            if out[r.start:r.end] != r.old:
                continue  # сдвиг/рассинхрон — пропускаем, не портим файл
            out = out[:r.start] + r.new + out[r.end:]
        return out

    def apply(self, scan: ScanResult, storage, session_id: int) -> dict:
        """Применить план: файлы переписываются полностью, а в журнал
        пишется один фрагмент на уникальную пару (kind, old, new) в файле —
        с числом вхождений. Все одинаковые значения заменяются разом."""
        applied_files = 0
        applied_replacements = 0
        applied_changes = 0
        errors: list[str] = []
        for plan in scan.plans:
            try:
                original, source = self._read(plan.path)
            except (OSError, TextDecodeError) as exc:
                errors.append(f"{plan.path}: чтение: {exc}")
                continue
            storage.save_file_backup(plan.path, original, session_id,
                                     encoding=textio.serialize_source(source))
            new_content = self.apply_plan_to_content(original, plan)
            if new_content == original:
                continue
            try:
                # запись: точный режим — переводы строк не переназначаются,
                # файл остаётся байт-в-байт таким же, кроме самих замен
                textio.write(self.root / plan.path, new_content, source)
            except (OSError, UnicodeEncodeError) as exc:
                errors.append(f"{plan.path}: запись: {exc}")
                continue
            applied_files += 1
            # дедупликация: один фрагмент (old -> new) — одна запись с числом
            # вхождений во всех контекстах файла (код, строки, комментарии)
            unique: dict[tuple[str, str], dict[str, Any]] = {}
            for r in plan.replacements:
                key = (r.old, r.new)
                slot = unique.setdefault(
                    key, {"kind": r.kind, "line": r.line, "count": 0})
                slot["count"] += 1
            for (old, new), slot in unique.items():
                storage.add_change(
                    session_id=session_id, scope="code", path=plan.path,
                    kind=slot["kind"], original=old, replaced=new,
                    line=slot["line"], occurrences=slot["count"],
                )
                applied_changes += 1
                applied_replacements += slot["count"]
        return {
            "applied_files": applied_files,
            "applied_replacements": applied_replacements,
            "applied_changes": applied_changes,
            "errors": errors,
        }

    # ---------- восстановление ----------

    @staticmethod
    def _is_token_char(ch: str) -> bool:
        """Символ лексического токена: буква любого алфавита, цифра или «_»."""
        return ch.isalnum() or ch == "_"

    @classmethod
    def _is_run_fragment(cls, text: str) -> bool:
        """Фрагмент — цельный лексический токен (буквы/цифры/подчёркивание)."""
        return bool(text) and all(cls._is_token_char(ch) for ch in text)

    @classmethod
    def _whole_run_at(cls, content: str, start: int, length: int) -> bool:
        """Границы фрагмента: не встроен в более длинный токен."""
        before = content[start - 1] if start > 0 else ""
        after = content[start + length] if start + length < len(content) else ""
        return ((not before or not cls._is_token_char(before))
                and (not after or not cls._is_token_char(after)))

    @classmethod
    def _multi_swap(cls, content: str, pairs: list[tuple[str, str]]) -> tuple[str, int]:
        """Однопроходная замена всех вхождений всех пар (old -> new).

        На каждой позиции выбирается самое длинное совпадение — это
        защищает от подмены части другой маски (d3 внутри d30). Токен-фрагменты
        заменяются только целиком: вхождение, встроенное в более длинный
        токен, который сам не является маской из пары, пропускается — иначе
        обезличивание задело бы чужой код (например, имя d3_units или библиотеку
        D3). Однопроходность гарантирует, что появившийся оригинал
        не перезаменяется. Возвращает (текст, число замен, найденные фрагменты)."""
        by_first: dict[str, list[tuple[str, str]]] = {}
        for old, new in pairs:
            if old and old != new:
                by_first.setdefault(old[0], []).append((old, new))
        if not by_first:
            return content, 0, set()
        for lst in by_first.values():
            lst.sort(key=lambda p: len(p[0]), reverse=True)
        out: list[str] = []
        found: set[str] = set()
        i = 0
        n = len(content)
        count = 0
        while i < n:
            for old, new in by_first.get(content[i], ()):
                if not content.startswith(old, i):
                    continue
                if (cls._is_run_fragment(old)
                        and not cls._whole_run_at(content, i, len(old))):
                    continue  # часть более длинного чужого токена — не трогаем
                out.append(new)
                found.add(old)
                i += len(old)
                count += 1
                break
            else:
                out.append(content[i])
                i += 1
        return "".join(out), count, found

    @staticmethod
    def _reinsert_removed(content: str, text: str, line: int | None) -> str:
        """Вернуть удалённый фрагмент (комментарий/докстринг): вставка
        на записанную строку с отступом соседней строки."""
        lines = content.split("\n")
        idx = min(max((line or 1) - 1, 0), len(lines))
        indent = ""
        for j in (idx, idx - 1):  # отступ строки вставки или строки выше
            if 0 <= j < len(lines) and lines[j].strip():
                indent = re.match(r"\s*", lines[j]).group(0)  # type: ignore[union-attr]
                break
        lines.insert(idx, indent + text)
        return "\n".join(lines)

    @staticmethod
    def _reinsert_line(content: str, text: str, line: int | None) -> str:
        """Вернуть строку, удалённую ручной правкой: текст — как был (с отступом),
        место — записанная позиция в файле после правки."""
        lines = content.split("\n")
        lines.insert(min(max((line or 1) - 1, 0), len(lines)), text)
        return "\n".join(lines)

    @staticmethod
    def _remove_fragment(content: str, text: str) -> tuple[str, int]:
        """Удалить все вхождения фрагмента; пустые строки — целиком."""
        removed = 0
        out_lines: list[str] = []
        for ln in content.split("\n"):
            if text in ln:
                stripped = ln.replace(text, "")
                removed += 1
                # строка без другого содержимого (только отступ) — не оставляем
                if stripped.strip():
                    out_lines.append(stripped)
                continue
            out_lines.append(ln)
        if removed == 0 and "\n" in text:  # многострочный фрагмент вне строк
            out = content.replace(text, "")
            if out != content:
                return out, 1
        return "\n".join(out_lines), removed

    def _apply_fragment_change(self, content: str, change: dict) -> tuple[str, int]:
        """Один шаг фрагментарного восстановления/повтора по записи журнала."""
        if change["status"] == "applied":      # отмена: replaced -> original
            old, new = change["replaced"], change["original"]
        else:                                  # повтор: original -> replaced
            old, new = change["original"], change["replaced"]
        if change["kind"] == KIND_MANUAL_DELETE:
            # строка, удалённая ручной правкой: отмена возвращает её точно
            # (с отступом) на своё место, повтор убирает строку целиком
            if change["status"] == "applied":
                return self._reinsert_line(content, change["original"],
                                           change.get("line")), 1
            return self._remove_fragment(content, change["original"])
        if old:  # обычная замена — все связанные вхождения разом
            content, n, _ = self._multi_swap(content, [(old, new)])
            return content, n
        # удалённый фрагмент: отмена — вставка на строку, повтор — удаление
        if change["status"] == "applied":
            return self._reinsert_removed(content, new, change.get("line")), 1
        return self._remove_fragment(content, new)

    def restore_all(self, storage, session_id: int | None = None) -> dict:
        """Полное фрагментарное восстановление: не перезапись из бэкапов,
        а повторный поиск обезличенных имён в текущих файлах и возврат
        оригиналов. Правки, сделанные в обезличенном проекте, сохраняются."""
        changes = storage.list_changes(scope="code", status="applied",
                                       limit=1_000_000)
        if session_id is not None:
            changes = [c for c in changes if c["session_id"] == session_id]
        by_path: dict[str, list[dict]] = {}
        for c in sorted(changes, key=lambda c: c["id"]):
            by_path.setdefault(c["path"], []).append(c)

        restored_files = 0
        restored_changes = 0
        missing: list[str] = []
        errors: list[str] = []
        for path, file_changes in by_path.items():
            target = self.root / path
            try:
                content, source = self._read(path)
            except (OSError, TextDecodeError) as exc:
                errors.append(f"{path}: чтение: {exc}")
                continue
            # кодировка/BOM/переносы — из бэкапа оригинала: после
            # обезличивания детектор определил бы их неправильно
            if hasattr(storage, "get_file_backup_source"):
                saved = storage.get_file_backup_source(path)
                if saved:
                    restored_source = textio.deserialize_source(saved)
                    if restored_source is not None:
                        source = restored_source
            original_content = content
            done_ids: list[int] = []
            # 1) все замены фрагментов файла — одним проходом (не меняют
            #    число строк; самое длинное совпадение побеждает)
            swaps = [(c["replaced"], c["original"])
                     for c in file_changes if c["replaced"]]
            if swaps:
                content, _, found = self._multi_swap(content, swaps)
            else:
                found = set()
            for c in file_changes:
                if not c["replaced"]:
                    continue
                if c["replaced"] in found:
                    done_ids.append(c["id"])
                else:
                    missing.append(
                        f"{path}: «{(c['replaced'] or c['original'])[:60]}» не найдено")
            # 2) возврат удалённых фрагментов — снизу вверх (строки не плывут)
            removed = [c for c in file_changes if not c["replaced"]]
            for c in sorted(removed, key=lambda c: c.get("line") or 0,
                            reverse=True):
                content, n = self._apply_fragment_change(content, c)
                if n:
                    done_ids.append(c["id"])
                else:
                    missing.append(f"{path}: удалённый фрагмент не возвращён")
            if content != original_content:
                try:
                    textio.write(target, content, source)
                    restored_files += 1
                except (OSError, UnicodeEncodeError) as exc:
                    errors.append(f"{path}: запись: {exc}")
                    continue
            restored_changes += len(done_ids)
            storage.mark_changes_restored(done_ids)
        return {
            "restored_files": restored_files,
            "restored_changes": restored_changes,
            "missing": missing,
            "errors": errors,
        }

    def restore_change(self, change: dict) -> dict:
        """Отменить применённую замену (вернуть original) или повторить
        восстановленную (заново заменить на replaced). Меняет статус записи
        журнала на противоположный. Замена касается всех связанных
        (одинаковых) значений фрагмента в файле."""
        path = change["path"]
        target = self.root / path
        content, source = self._read(path)
        new_content, n = self._apply_fragment_change(content, change)
        if not n:
            raise ValueError(f"Фрагмент не найден в {path} "
                             "(файл изменён вне журнала)")
        textio.write(target, new_content, source)
        new_status = "restored" if change["status"] == "applied" else "applied"
        return {"ok": True, "status": new_status, "affected": n}
