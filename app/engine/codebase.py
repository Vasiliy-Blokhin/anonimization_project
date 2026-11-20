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
"""
from __future__ import annotations

import ast
import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import MAX_FILE_SIZE_BYTES, SKIP_DIRS
from .identifiers import Occurrence, extract_occurrences, find_endpoints, language_for
from .keywords import KeywordSet
from .namer import NeutralNamer

TEXT_EXTENSIONS = {
    "py", "pyw", "pyi", "js", "jsx", "ts", "tsx", "mjs", "cjs", "vue",
    "sql", "sqlx", "java", "kt", "go", "cs", "php", "rb", "c", "h",
    "cpp", "hpp", "rs", "html", "htm", "css", "scss", "less", "sh",
    "bash", "yaml", "yml", "json", "json5", "xml", "md", "txt", "ini",
    "cfg", "conf", "toml", "env", "properties", "gradle", "tf", "graphql",
    "gql", "proto", "lua", "r", "swift", "m", "mm", "scala", "pl", "pm",
}

IDENT_IN_STRING_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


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
                 options: ScanOptions | None = None):
        self.root = Path(root).resolve()
        self.keywords = keywords
        self.namer = namer or NeutralNamer()
        self.options = options or ScanOptions()
        self._ignore_patterns: list[str] = self._read_gitignore()

    # ---------- обход файлов ----------

    def _read_gitignore(self) -> list[str]:
        patterns: list[str] = []
        gi = self.root / ".gitignore"
        if gi.is_file():
            try:
                for line in gi.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if line and not line.startswith("#"):
                        patterns.append(line.lstrip("/").rstrip("/"))
            except OSError:
                pass
        return patterns

    def _is_ignored(self, rel: Path) -> bool:
        posix = rel.as_posix()
        if rel.name == ".gitignore":
            return False
        for pat in self._ignore_patterns:
            if fnmatch.fnmatch(posix, pat) or fnmatch.fnmatch(rel.name, pat):
                return True
            if posix.startswith(pat + "/"):  # паттерн каталога
                return True
        return False

    def iter_files(self) -> list[Path]:
        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(
                d for d in dirnames
                if d not in SKIP_DIRS and not self._is_ignored(Path(dirpath, d).relative_to(self.root))
            )
            for name in sorted(filenames):
                p = Path(dirpath) / name
                ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
                if ext not in TEXT_EXTENSIONS:
                    continue
                rel = p.relative_to(self.root)
                if self._is_ignored(rel):
                    continue
                try:
                    if p.stat().st_size > MAX_FILE_SIZE_BYTES:
                        continue
                except OSError:
                    continue
                files.append(rel)
        return files

    # ---------- планирование замен ----------

    @staticmethod
    def _py_docstring_spans(code: str) -> list[tuple[int, int]]:
        """Абсолютные офсеты строковых литералов-докстрингов Python (ast)."""
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError):
            return []
        lines = code.splitlines(keepends=True)
        if not lines:
            return []
        starts = [0]
        for ln in lines[:-1]:
            starts.append(starts[-1] + len(ln))
        spans: list[tuple[int, int]] = []
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if not body:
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
            spans.append((starts[first.lineno - 1] + first.col_offset,
                          starts[end_lineno - 1] + end_col))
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
        """Замены внутри строкового литерала (в т.ч. SQL и эндпоинты)."""
        spans: list[tuple[int, int, str, str]] = []  # s,e,old,new (офсеты в text)
        covered = [False] * len(text)

        # 1) эндпоинты: маскировка по сегментам пути
        for s, e, path in find_endpoints(text):
            for m in IDENT_IN_STRING_RE.finditer(path):
                seg = m.group(0)
                masked = self.namer.segment_mask(seg, self.keywords)
                if masked and masked != seg:
                    spans.append((s + m.start(), s + m.end(), seg, masked))
                    for k in range(s + m.start(), s + m.end()):
                        covered[k] = True

        # 2) идентификаторы внутри строки (SQL: SELECT customer_name FROM ...)
        for m in IDENT_IN_STRING_RE.finditer(text):
            if any(covered[m.start():m.end()]):
                continue
            seg = m.group(0)
            masked = self.namer.segment_mask(seg, self.keywords)
            if masked and masked != seg:
                spans.append((m.start(), m.end(), seg, masked))
                for k in range(m.start(), m.end()):
                    covered[k] = True

        # 3) остаток — маскировка слов и фраз
        for m in re.finditer(r"[A-Za-zА-Яа-яЁё]+", text):
            if any(covered[m.start():m.end()]):
                continue
            token = m.group(0)
            hit = self.keywords.match_substring(token)
            if hit:
                masked = self.namer.mask_text(token, self.keywords)
                if masked != token:
                    spans.append((m.start(), m.end(), token, masked))

        # 4) многословные фразы через пробелы
        for ph in self.keywords.phrases:
            rx = re.compile(re.escape(ph).replace(r"\ ", r"\s+"), re.IGNORECASE)
            for m in rx.finditer(text):
                if any(covered[m.start():m.end()]):
                    continue
                frag = m.group(0)
                masked = self.namer.mask_text(frag, self.keywords)
                if masked != frag:
                    spans.append((m.start(), m.end(), frag, masked))

        for s, e, old, new in sorted(spans):
            out.append(Replacement("string", old, new, base + s, base + e, line))

    def _plan_file(self, rel: Path) -> FilePlan:
        lang = language_for(rel.name)
        abs_path = self.root / rel
        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return FilePlan(rel.as_posix(), lang)
        occ = extract_occurrences(code, lang)
        plan = FilePlan(rel.as_posix(), lang)
        out: list[Replacement] = []
        # докстринги: Python — литералы из ast; JS-подобные — JSDoc /** */
        doc_spans: list[tuple[int, int]] = []
        if lang == "py":
            doc_spans = self._py_docstring_spans(code)

        def in_doc_spans(start: int, end: int) -> bool:
            return any(s <= start and end <= e for s, e in doc_spans)

        for o in occ:
            if o.kind == "identifier":
                masked = self.namer.segment_mask(o.text, self.keywords)
                if masked and masked != o.text:
                    out.append(Replacement("identifier", o.text, masked, o.start, o.end, o.line))
            elif o.kind == "string":
                if in_doc_spans(o.start, o.end):
                    self._plan_prose(o, "docstring", out)
                else:
                    inner = o.text[1:-1] if len(o.text) >= 2 else o.text
                    self._plan_string(inner, o.start + 1, o.line, out)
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

    def build_plan(self) -> ScanResult:
        result = ScanResult(root=str(self.root))
        for rel in self.iter_files():
            result.files_scanned += 1
            plan = self._plan_file(rel)
            if plan.changed:
                result.files_matched += 1
                result.plans.append(plan)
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
            abs_path = self.root / plan.path
            try:
                original = abs_path.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                errors.append(f"{plan.path}: чтение: {exc}")
                continue
            storage.save_file_backup(plan.path, original, session_id)
            new_content = self.apply_plan_to_content(original, plan)
            if new_content == original:
                continue
            try:
                abs_path.write_text(new_content, encoding="utf-8", newline="")
            except OSError as exc:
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

    _RUN_CHARS = frozenset(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")

    @classmethod
    def _is_run_fragment(cls, text: str) -> bool:
        """Фрагмент — цельный лексический токен (буквы/цифры/подчёркивание)."""
        return bool(text) and all(ch in cls._RUN_CHARS for ch in text)

    @classmethod
    def _whole_run_at(cls, content: str, start: int, length: int) -> bool:
        """Границы фрагмента: не встроен в более длинный токен."""
        before = content[start - 1] if start > 0 else ""
        after = content[start + length] if start + length < len(content) else ""
        return ((not before or before not in cls._RUN_CHARS)
                and (not after or after not in cls._RUN_CHARS))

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
                content = target.read_text(encoding="utf-8", errors="ignore")
            except OSError as exc:
                errors.append(f"{path}: чтение: {exc}")
                continue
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
                    target.write_text(content, encoding="utf-8", newline="")
                    restored_files += 1
                except OSError as exc:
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
        content = target.read_text(encoding="utf-8", errors="ignore")
        new_content, n = self._apply_fragment_change(content, change)
        if not n:
            raise ValueError(f"Фрагмент не найден в {path} "
                             "(файл изменён вне журнала)")
        target.write_text(new_content, encoding="utf-8", newline="")
        new_status = "restored" if change["status"] == "applied" else "applied"
        return {"ok": True, "status": new_status, "affected": n}
