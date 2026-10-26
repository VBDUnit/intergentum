# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""JSON с комментариями (JSONC): так пишут конфиги VS Code и Zed — `//` и `/* */` вне строк, висячие запятые перед `}`
и `]`. Снятие комментариев — посимвольно с учётом строк и экранирования, затем строгий разбор stdlib `json`."""
import json


def strip(text):
    """Текст JSONC → текст JSON. Позиции строк сохраняются (комментарий заменяется пробелами, переводы строк
    остаются) — ошибка разбора называет строку исходного файла."""
    out = []
    i = 0
    length = len(text)
    in_string = False
    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == '\\' and i + 1 < length:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == '/' and i + 1 < length and text[i + 1] == '/':
            end = text.find('\n', i)
            end = length if end < 0 else end
            out.append(' ' * (end - i))
            i = end
            continue
        if ch == '/' and i + 1 < length and text[i + 1] == '*':
            end = text.find('*/', i + 2)
            end = length if end < 0 else end + 2
            out.append(''.join(c if c == '\n' else ' ' for c in text[i:end]))
            i = end
            continue
        out.append(ch)
        i += 1
    return _drop_trailing_commas(''.join(out))


def _drop_trailing_commas(text):
    out = list(text)
    in_string = False
    i = 0
    last_comma = None
    while i < len(out):
        ch = out[i]
        if in_string:
            if ch == '\\':
                i += 2
                continue
            if ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            last_comma = None
        elif ch == ',':
            last_comma = i
        elif ch in '}]':
            if last_comma is not None:
                out[last_comma] = ' '
            last_comma = None
        elif not ch.isspace():
            last_comma = None
        i += 1
    return ''.join(out)


def loads(text):
    """JSONC → значение; битый текст — `ValueError` stdlib с номером строки."""
    return json.loads(strip(text))
