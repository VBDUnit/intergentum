# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

"""
Виды токенов и сам токен (слой 3).

Лексер режет исходный текст на эти токены, парсер (слой 4) собирает из них дерево.
Позиция (Position) проставляется на КАЖДОМ токене — по ней потом показываются ошибки.
"""

from collections import namedtuple


class Tok:
    """Виды токенов (строковые метки)."""
    NUMBER = "NUMBER"        # число; value = готовое int или float
    STRING = "STRING"        # обычная/сырая строка; value = готовая str (экранирование разобрано)
    BYTES = "BYTES"          # литерал байтов b'...'; value = готовые bytes (экранирование разобрано)
    FSTRING = "FSTRING"      # f-строка; value = (сырая?, шаблон между кавычками); разбор {…} — в парсере
    NAME = "NAME"            # идентификатор ИЛИ ключевое слово; value = текст имени
    OP = "OP"                # оператор/пунктуация; value = сам символ(ы), напр. "**", ":="
    NEWLINE = "NEWLINE"      # конец логической строки
    INDENT = "INDENT"        # начался блок (отступ увеличился)
    DEDENT = "DEDENT"        # кончился блок (отступ уменьшился)
    ENDMARKER = "ENDMARKER"  # конец ввода


# Токен: вид, значение, позиция (строка/столбец с 1).
Token = namedtuple("Token", ["type", "value", "position"])


class _FStringToken(Token):
    """Токен с координатами первого символа после открывающих кавычек."""

    def __new__(cls, type_, value, position, body_pos=None):
        token = super().__new__(cls, type_, value, position)
        token.body_pos = body_pos
        return token


# Ключевые слова Typhon. Лексер выдаёт их как NAME; парсер различает по этому набору.
# `def`, `return`, `global` сюда не входят: парсер узнаёт их по имени в начале инструкции,
# поэтому вне этой позиции они остаются обычными именами. Классов и импортов в языке нет.
KEYWORDS = frozenset({
    "if", "elif", "else", "while", "for", "in",
    "and", "or", "not", "is",
    "True", "False", "None",
    "break", "continue", "pass",
    # 0.9.0: оператор `with` (как `using` в C#). `as` — его часть и часть `import ... as`.
    "with", "as", "try", "except", "finally", "raise", "assert",
})
