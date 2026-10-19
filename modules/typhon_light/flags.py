# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Флаги регулярных выражений по именам — одно место для тулов, утверждений, эффекторов и публичных функций.

Имена и значения — как у питоновского `re`: так их принимает движок `tre` (Typhon.md, «Внутри языка»)."""

FLAGS = {'I': 2, 'IGNORECASE': 2, 'M': 8, 'MULTILINE': 8, 'S': 16, 'DOTALL': 16, 'X': 64, 'VERBOSE': 64,
         'A': 256, 'ASCII': 256}
SEPARATORS = (',', '|', ';')
PREFIX = 'RE.'


class UnknownFlagError(ValueError):
    """Имя флага не из перечня; `flag` — как написано."""

    def __init__(self, flag):
        super().__init__(f'неизвестный флаг регулярного выражения «{flag}»; допустимы: {", ".join(sorted(FLAGS))}')
        self.flag = flag


def parse(value):
    """Список имён (через запятую, пробел или `|`; `re.` впереди допустим) или число → битовая маска движка."""
    if value is None:
        return 0
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = value
    for separator in SEPARATORS:
        text = text.replace(separator, ' ')
    mask = 0
    for word in text.split():
        name = word.upper()
        if name.startswith(PREFIX):
            name = name[len(PREFIX):]
        if name not in FLAGS:
            raise UnknownFlagError(word)
        mask |= FLAGS[name]
    return mask
