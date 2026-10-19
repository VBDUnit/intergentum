# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текст файла настроек ↔ байты: BOM и стиль переводов строк (заход К-1 ТЗ 2.6). Чистые функции без ядра.

Файлы настроек — UTF-8 (`tomllib` другого не читает). BOM и `\\r\\n` — вид файла, который правка целиком обязана
сохранить: операторский редактор на Windows пишет так, и пересохранение системой не должно менять каждую строку."""
import tomllib

#: Маркер порядка байт UTF-8.
BOM = b'\xef\xbb\xbf'
CRLF = '\r\n'
LF = '\n'

__all__ = ('BOM', 'CRLF', 'LF', 'split_text', 'join_text', 'toml_error_line', 'parse_toml')


def split_text(data):
    """Байты файла → `(текст, bom, newline)`: текст без BOM и с переводами `\\n`; стиль — по первому переводу строки
    (`\\n`, если переводов нет). `UnicodeDecodeError` — файл не UTF-8."""
    bom = data.startswith(BOM)
    text = (data[len(BOM):] if bom else data).decode('utf-8')
    first = text.find(LF)
    newline = CRLF if first > 0 and text[first - 1] == '\r' else LF
    if newline == CRLF:
        text = text.replace(CRLF, LF)
    return text, bom, newline


def join_text(text, bom, newline):
    """Текст с переводами `\\n` → байты файла в прежнем виде: BOM и стиль переводов строк как были."""
    body = text.replace(CRLF, LF)
    if newline == CRLF:
        body = body.replace(LF, CRLF)
    data = body.encode('utf-8')
    return BOM + data if bom else data


def toml_error_line(error):
    """Номер строки из ошибки `tomllib` («… (at line 2, column 12)»), либо `None`."""
    text = str(error)
    marker = '(at line '
    index = text.rfind(marker)
    if index < 0:
        return None
    digits = ''
    for char in text[index + len(marker):]:
        if not char.isdigit():
            break
        digits += char
    return int(digits) if digits else None


def parse_toml(text):
    """`tomllib.loads` с одним типом ошибки наружу: `(значения, None)` либо `(None, (сообщение, строка))`."""
    try:
        return tomllib.loads(text), None
    except tomllib.TOMLDecodeError as error:
        return None, (str(error), toml_error_line(error))
