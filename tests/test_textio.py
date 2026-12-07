"""Чтение/запись текстовых файлов с сохранением кодировки и переносов строк.

Контракт точности: decode НЕ нормализует переносы — текст движка повторяет
файл байт-в-байт (смешанные CRLF/LF и одиночные CR сохраняются), офсеты
лексера строятся по исходным позициям. encode записывает такой текст как
есть; доминирующий стиль (newline) применяется только к тексту, собранному
из частей без переносов.
"""
from __future__ import annotations

import codecs

import pytest

from app.engine.textio import TextDecodeError, TextSource, decode, encode, read, write


def test_utf8_plain():
    assert decode("привет\nмир\n".encode("utf-8")) == ("привет\nмир\n", TextSource("utf-8"))


def test_utf8_bom_and_crlf_restored_on_write():
    data = codecs.BOM_UTF8 + "заказ = 1\r\n".encode("utf-8")
    text, source = decode(data)
    assert text == "заказ = 1\r\n"          # точный режим: без нормализации
    assert source == TextSource("utf-8", codecs.BOM_UTF8, "\r\n")
    assert encode(text, source) == data


def test_crlf_preserved():
    text, source = decode(b"a\r\nb\r\n")
    assert text == "a\r\nb\r\n" and source.newline == "\r\n"
    assert encode(text, source) == b"a\r\nb\r\n"


def test_mixed_eol_preserved():
    """Смешанные CRLF/LF больше не «голосуются» большинством — точный байт-в-байт."""
    data = b"order = 1\r\nx = 2\ny = 3\r\nz = 4\n"
    text, source = decode(data)
    assert text == "order = 1\r\nx = 2\ny = 3\r\nz = 4\n"
    assert encode(text, source) == data


def test_cp1251_detected_and_kept():
    data = "// Заказ\r\n".encode("cp1251")
    text, source = decode(data)
    assert text == "// Заказ\r\n" and source.encoding == "cp1251"
    assert encode(text.replace("Заказ", "Блок"), source) == "// Блок\r\n".encode("cp1251")


def test_utf16_bom_roundtrip():
    data = "SELECT имя".encode("utf-16")
    text, source = decode(data)
    assert text == "SELECT имя" and source.encoding == "utf-16-le"
    assert encode(text, source) == data


def test_synthetic_text_gets_dominant_style():
    """Текст без «\r» (собранный из частей) — переводы переводятся в стиль файла."""
    source = decode(b"a\r\nb\r\n")[1]
    assert encode("x\ny\n", source) == b"x\r\ny\r\n"
    lf = decode(b"a\nb\n")[1]
    assert encode("x\ny\n", lf) == b"x\ny\n"


def test_binary_rejected():
    with pytest.raises(TextDecodeError):
        decode(b"PK\x03\x04\x00\x00\xff")


def test_read_write_roundtrip(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"x = 1\r\ny = 2\r\n")
    text, source = read(path)
    write(path, text.replace("1", "3"), source)
    assert path.read_bytes() == b"x = 3\r\ny = 2\r\n"


def test_serialized_source_roundtrip():
    from app.engine.textio import deserialize_source, serialize_source
    data = codecs.BOM_UTF16_LE + "заказ\r\n".encode("utf-16-le")
    _, source = decode(data)
    assert deserialize_source(serialize_source(source)) == source
    assert deserialize_source("") is None
    assert deserialize_source("not json") is None
    assert deserialize_source('{"bom":"zz"}') is None
