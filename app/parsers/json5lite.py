"""Разбор подмножества JSON5 без внешних зависимостей.

Витрины кейса содержат JavaScript-литералы, а не строгий JSON: ключи без
кавычек, одинарные кавычки, висячие запятые, комментарии, шестнадцатеричные
числа, `undefined` и ссылки на переменные (`logo: brandLogo`).

Публичный API пакета pyjson5 — это `loads`/`load`; функции `parse` с
параметром `consume_trailing` в нём нет. Чтобы парсер витрин не зависел от
версии сторонней библиотеки, разбор массива сделан здесь.

Главная особенность: текст берётся из HTML-документа, поэтому после
закрывающей скобки массива может идти произвольный JavaScript. Парсер
останавливается на первой сбалансированной скобке и не требует, чтобы
остаток строки был корректным.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

__all__ = ["Json5Error", "parse_array"]

_WS = " \t\r\n ﻿"
_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER_RE = re.compile(
    r"""
    [+-]?
    (?:
        0[xX][0-9a-fA-F]+
      | 0[bB][01]+
      | 0[oO][0-7]+
      | (?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?
    )
    """,
    re.VERBOSE,
)
_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "v": "\v",
    "0": "\0",
    "\\": "\\",
    "/": "/",
    "'": "'",
    '"': '"',
}


class Json5Error(ValueError):
    """Текст не является корректным JSON5-массивом."""


class _Reader:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.length = len(text)

    # --- низкий уровень -------------------------------------------------
    def error(self, message: str) -> Json5Error:
        line = self.text.count("\n", 0, self.pos) + 1
        column = self.pos - self.text.rfind("\n", 0, self.pos)
        return Json5Error(f"{message} (строка {line}, символ {column})")

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < self.length else ""

    def skip(self) -> None:
        """Пропускает пробелы и комментарии."""
        while self.pos < self.length:
            char = self.text[self.pos]
            if char in _WS:
                self.pos += 1
                continue
            if char == "/" and self.pos + 1 < self.length:
                nxt = self.text[self.pos + 1]
                if nxt == "/":
                    end = self.text.find("\n", self.pos)
                    self.pos = self.length if end < 0 else end + 1
                    continue
                if nxt == "*":
                    end = self.text.find("*/", self.pos + 2)
                    if end < 0:
                        raise self.error("незакрытый комментарий")
                    self.pos = end + 2
                    continue
            return

    def expect(self, char: str) -> None:
        self.skip()
        if self.peek() != char:
            raise self.error(f"ожидался символ {char!r}")
        self.pos += 1

    # --- значения -------------------------------------------------------
    def value(self):
        self.skip()
        if self.pos >= self.length:
            raise self.error("неожиданный конец текста")
        char = self.peek()
        if char == "{":
            return self.object()
        if char == "[":
            return self.array()
        if char in "'\"":
            return self.string()
        if char in "+-.0123456789":
            return self.number()
        return self.identifier()

    def object(self) -> dict:
        self.expect("{")
        result: dict = {}
        while True:
            self.skip()
            if self.peek() == "}":
                self.pos += 1
                return result
            if self.peek() in "'\"":
                key = self.string()
            else:
                key = self.identifier_text()
            self.expect(":")
            result[key] = self.value()
            self.skip()
            if self.peek() == ",":
                self.pos += 1
                continue
            if self.peek() == "}":
                self.pos += 1
                return result
            raise self.error("ожидалась ',' или '}'")

    def array(self) -> list:
        self.expect("[")
        result: list = []
        while True:
            self.skip()
            if self.peek() == "]":
                self.pos += 1
                return result
            result.append(self.value())
            self.skip()
            if self.peek() == ",":
                self.pos += 1
                continue
            if self.peek() == "]":
                self.pos += 1
                return result
            raise self.error("ожидалась ',' или ']'")

    def identifier_text(self) -> str:
        self.skip()
        match = _IDENT_RE.match(self.text, self.pos)
        if not match:
            raise self.error("ожидалось имя свойства")
        self.pos = match.end()
        return match.group(0)

    def identifier(self):
        name = self.identifier_text()
        if name == "true":
            return True
        if name == "false":
            return False
        if name in {"null", "undefined", "NaN", "Infinity"}:
            return None
        # Ссылка на переменную: значение из HTML-шаблона, а не данные товара.
        return None

    def number(self):
        match = _NUMBER_RE.match(self.text, self.pos)
        if not match:
            raise self.error("некорректное число")
        self.pos = match.end()
        raw = match.group(0)
        try:
            if raw[:2].lower() == "0x":
                return int(raw, 16)
            if raw[:2].lower() == "0b":
                return int(raw, 2)
            if raw[:2].lower() == "0o":
                return int(raw, 8)
            if any(mark in raw for mark in ".eE"):
                return float(Decimal(raw))
            return int(raw)
        except (InvalidOperation, ValueError) as exc:
            raise self.error(f"некорректное число {raw!r}") from exc

    def string(self) -> str:
        quote = self.peek()
        self.pos += 1
        chunks: list[str] = []
        while True:
            if self.pos >= self.length:
                raise self.error("незакрытая строка")
            char = self.text[self.pos]
            if char == "\\":
                self.pos += 1
                if self.pos >= self.length:
                    raise self.error("незавершённая escape-последовательность")
                esc = self.text[self.pos]
                if esc == "u":
                    hex_digits = self.text[self.pos + 1 : self.pos + 5]
                    if len(hex_digits) != 4 or not all(c in "0123456789abcdefABCDEF" for c in hex_digits):
                        raise self.error("некорректная \\u-последовательность")
                    chunks.append(chr(int(hex_digits, 16)))
                    self.pos += 5
                    continue
                if esc == "x":
                    hex_digits = self.text[self.pos + 1 : self.pos + 3]
                    if len(hex_digits) != 2 or not all(c in "0123456789abcdefABCDEF" for c in hex_digits):
                        raise self.error("некорректная \\x-последовательность")
                    chunks.append(chr(int(hex_digits, 16)))
                    self.pos += 3
                    continue
                if esc == "\n":
                    self.pos += 1
                    continue
                chunks.append(_ESCAPES.get(esc, esc))
                self.pos += 1
                continue
            if char == quote:
                self.pos += 1
                return "".join(chunks)
            chunks.append(char)
            self.pos += 1


def parse_array(text: str) -> list:
    """Читает первый JSON5-массив в тексте и игнорирует остаток документа.

    Хвост после массива намеренно не проверяется: в HTML-витринах за данными
    идёт исполняемый JavaScript.
    """
    reader = _Reader(text)
    reader.skip()
    if reader.peek() != "[":
        raise reader.error("массив товаров не найден")
    return reader.array()
