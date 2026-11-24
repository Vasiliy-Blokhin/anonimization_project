"""Чтение и запись текстовых файлов с сохранением кодировки и переносов строк.

Движок работает с текстом, приведённым к переводам строк «\\n». Кодировка
файла (UTF-8 с BOM или без, UTF-16/UTF-32 с BOM, windows-1251 для
однобайтовой кириллицы) и стиль переносов (CRLF/LF) определяются при чтении
и воспроизводятся при записи: обезличивание не меняет ни кодировку файла,
ни переносы строк.
"""
from __future__ import annotations

import codecs
from dataclasses import dataclass
from pathlib import Path

# BOM UTF-32 начинается с байтов BOM UTF-16 — проверяется первым
_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
)
CYRILLIC_ENCODING = "cp1251"


class TextDecodeError(ValueError):
    """Файл не является текстом (двоичные данные)."""


@dataclass(frozen=True)
class TextSource:
    """Как файл хранится на диске: кодировка, BOM и перевод строк."""
    encoding: str = "utf-8"
    bom: bytes = b""
    newline: str = "\n"


def _detect(data: bytes) -> TextSource:
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return TextSource(encoding, bom)
    try:
        data.decode("utf-8")
        return TextSource("utf-8")
    except UnicodeDecodeError:
        pass
    if b"\x00" in data:
        raise TextDecodeError("двоичные данные")
    try:
        data.decode(CYRILLIC_ENCODING)
        return TextSource(CYRILLIC_ENCODING)
    except UnicodeDecodeError:
        return TextSource("latin-1")  # любой набор байтов сохраняется побайтно


def decode(data: bytes) -> tuple[str, TextSource]:
    """Байты файла → (текст с «\\n», параметры исходного файла)."""
    source = _detect(data)
    text = data[len(source.bom):].decode(source.encoding)
    # доминирующий стиль переносов воспроизводится при записи
    crlf = text.count("\r\n")
    newline = "\r\n" if crlf > text.count("\n") - crlf else "\n"
    return text.replace("\r\n", "\n"), TextSource(source.encoding, source.bom, newline)


def encode(text: str, source: TextSource) -> bytes:
    return source.bom + text.replace("\n", source.newline).encode(source.encoding)


def read(path: Path) -> tuple[str, TextSource]:
    return decode(path.read_bytes())


def write(path: Path, text: str, source: TextSource) -> None:
    path.write_bytes(encode(text, source))
