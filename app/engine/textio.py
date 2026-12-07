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
    """Байты файла → (текст как есть, параметры исходного файла).

    Переводы строк не нормализуются: офсеты лексера и планов корректны и
    на CRLF, а при записи точный режим (newline='') воспроизводит файл
    байт-в-байт. Доминирующий стиль (для режима слияния) считается здесь
    же и хранится в TextSource.
    """
    source = _detect(data)
    text = data[len(source.bom):].decode(source.encoding)
    crlf = text.count("\r\n")
    newline = "\r\n" if crlf > text.count("\n") - crlf else "\n"
    return text, TextSource(source.encoding, source.bom, newline)


def encode(text: str, source: TextSource) -> bytes:
    # Точный режим: текст движка — исходные байты файла (без нормализации
    # переносов), поэтому при наличии «\r» он записывается как есть.
    # Доминирующий стиль применяется только к тексту, собранному из частей
    # без переносов (вставки строк восстановления) — «\n» в нём означает
    # «перевод строки файла», и он переводится в стиль оригинала.
    if "\r" in text or not source.newline:
        return source.bom + text.encode(source.encoding)
    return source.bom + text.replace("\n", source.newline).encode(source.encoding)


def read(path: Path) -> tuple[str, TextSource]:
    return decode(path.read_bytes())


def write(path: Path, text: str, source: TextSource) -> None:
    path.write_bytes(encode(text, source))


# сериализация TextSource для журнала: кодировка/BOM/переносы не теряются,
# и восстановление записывает файл в исходной кодировке, а не в
# пере-детектированной (после обезличивания в cp1251-файле может не
# остаться кириллицы — детектор сказал бы utf-8)
import json as _json


def serialize_source(source: TextSource) -> str:
    """TextSource → JSON-строка для хранения в журнале."""
    return _json.dumps({"encoding": source.encoding,
                        "bom": source.bom.hex(),
                        "newline": source.newline})


def deserialize_source(data: str) -> TextSource | None:
    """JSON-строка журнала → TextSource; None — нет данных или формат чужой."""
    try:
        raw = _json.loads(data)
        return TextSource(encoding=raw["encoding"],
                          bom=bytes.fromhex(raw["bom"]),
                          newline=raw["newline"])
    except (ValueError, KeyError, TypeError):
        return None
